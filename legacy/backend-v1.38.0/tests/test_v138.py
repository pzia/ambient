from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.document_jobs import (
    enqueue_document_generation,
    enqueue_missing_batch_documents,
    get_document_generation_job,
    recover_document_generation_jobs,
    run_one_pending_document_job,
)
from ambient_transcriber.storage import (
    close_session,
    complete_batch_transcription,
    create_batch_transcription,
    create_session,
    initialize_database,
    insert_transcription,
    list_session_documents,
    read_connection,
    prune_completed_batch_checkpoints,
)
from ambient_transcriber.persistence.db import connection


class _FakeChatClient:
    def __init__(self, content: str = "# Document\n\nOK") -> None:
        self.content = content
        self.calls = 0

    def chat_completion(self, **kwargs):
        self.calls += 1
        return {"choices": [{"message": {"content": self.content}, "finish_reason": "stop"}]}


class V138Tests(unittest.TestCase):
    def _cfg(self, td: str) -> AppConfig:
        cfg = AppConfig()
        cfg.storage.database_path = Path(td) / "db.sqlite3"
        cfg.documents.provider = "main"
        cfg.documents.model = "doc-model"
        cfg.documents.jobs.retry_initial_seconds = 1
        cfg.documents.jobs.retry_max_seconds = 2
        initialize_database(cfg.storage.database_path)
        return cfg

    def _session_with_text(self, cfg: AppConfig) -> int:
        sid = create_session(
            cfg.storage.database_path,
            origin="live_capture",
            started_at="2026-10-19T10:00:00+02:00",
            title="Test async",
        )
        insert_transcription(
            cfg.storage.database_path,
            session_id=sid,
            source_kind="microphone",
            source_node="mic",
            capture_started_at="2026-10-19T10:00:00+02:00",
            payload={"segments": [{"start": 0.0, "end": 2.0, "speaker": "S1", "text": "Bonjour le monde"}]},
            stt_engine="fake",
        )
        return sid

    def _completed_batch(self, cfg: AppConfig, *, batch_id: str = "b1") -> int:
        sid = create_session(
            cfg.storage.database_path,
            origin="live_capture",
            started_at="2026-10-19T10:00:00+02:00",
            title="Batch",
        )
        close_session(cfg.storage.database_path, sid)
        create_batch_transcription(
            cfg.storage.database_path,
            batch_id=batch_id,
            session_id=sid,
            backend="local_whisper",
            model="small",
            language="fr",
            config_hash="cfg",
            config={},
            source_hash="src",
            source={},
            retention_lease_id=f"lease-{batch_id}",
            retention_hours=1,
        )
        with connection(cfg.storage.database_path) as con:
            cur = con.execute(
                """INSERT INTO session_audio_archives(session_id,audio_path,started_at,duration_ms,size_bytes,state,created_at)
                   VALUES (?,?,?,1000,10,'retained',?)""",
                (sid, str(Path(cfg.storage.database_path).with_name(f"{batch_id}.wav")), "2026-10-19T10:00:00+02:00", "2026-10-19T10:00:00+02:00"),
            )
            archive_id = int(cur.lastrowid)
            con.execute(
                """INSERT INTO batch_transcription_chunks(
                       batch_transcription_id,archive_id,clip_start_ms,clip_end_ms,segments_json,warnings_json,
                       cluster_state_json,processing_seconds,stt_engine,completed_at
                   ) VALUES (?,?,0,1000,'[]','[]',?,0.1,'fake',?)""",
                (batch_id, archive_id, '{"large":"' + ('x' * 10000) + '"}', "2026-10-19T10:01:00+02:00"),
            )
        result = complete_batch_transcription(
            cfg.storage.database_path,
            batch_id=batch_id,
            segments=[{"started_at_ms": 0, "ended_at_ms": 1000, "text": "Bonjour batch", "speaker_cluster": "S1"}],
            markdown="# Transcript batch\n\nS1: Bonjour batch\n",
            filename="batch.md",
            engine_name="fake",
            warnings=[],
            cleanup_enabled=False,
        )
        self.assertEqual(result["checkpoint_rows_pruned"], 1)
        return sid

    def test_schema_and_config_v138(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.toml"
            cfg_path.write_text(
                """
[documents.jobs]
enabled = true
retry_initial_seconds = 5
retry_max_seconds = 30
max_attempts = 7

[batch.documents]
generate_conversation = true
generate_summary = false
only_if_missing = true
""",
                encoding="utf-8",
            )
            cfg = load_config(cfg_path)
            self.assertEqual(cfg.documents.jobs.retry_initial_seconds, 5)
            self.assertEqual(cfg.documents.jobs.max_attempts, 7)
            self.assertTrue(cfg.batch.documents.generate_conversation)
            self.assertFalse(cfg.batch.documents.generate_summary)
            info = initialize_database(Path(td) / "db.sqlite3")
            self.assertEqual(info["schema_version"], 25)
            self.assertEqual(_openapi_spec()["info"]["version"], "1.29.0")

    def test_document_post_is_transactional_async_and_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._session_with_text(cfg)
            app = ApiApplication(cfg)
            with patch("ambient_transcriber.documents.provider_client", side_effect=AssertionError("LLM must not be called by POST")):
                response = app.dispatch("POST", f"/api/v1/sessions/{sid}/documents", {"mode": "summary"})
                self.assertEqual(response.status, 202)
                self.assertEqual(response.body["state"], "pending")
                second = app.dispatch("POST", f"/api/v1/sessions/{sid}/documents", {"mode": "summary"})
                self.assertEqual(second.status, 202)
                self.assertEqual(second.body["id"], response.body["id"])
                self.assertTrue(second.body["deduplicated"])
            status = app.dispatch("GET", f"/api/v1/document-jobs/{response.body['id']}")
            self.assertEqual(status.status, 200)
            self.assertEqual(status.body["state"], "pending")

    def test_document_job_retries_then_completes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._session_with_text(cfg)
            job = enqueue_document_generation(cfg, sid, mode="summary")
            with patch("ambient_transcriber.documents.provider_client", side_effect=RuntimeError("llm unavailable")):
                first = run_one_pending_document_job(cfg)
            self.assertEqual(first["state"], "retry_wait")
            self.assertIn("llm unavailable", first["last_error"])
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE document_generation_jobs SET next_attempt_at=NULL WHERE id=?", (job["id"],))
            client = _FakeChatClient("# Résumé\n\nDisponible")
            with patch("ambient_transcriber.documents.provider_client", return_value=client):
                second = run_one_pending_document_job(cfg)
            self.assertEqual(second["state"], "completed")
            self.assertEqual(client.calls, 1)
            self.assertEqual(len([d for d in list_session_documents(cfg.storage.database_path, sid) if d["mode"] == "summary"]), 1)

    def test_running_document_job_is_recovered_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._session_with_text(cfg)
            job = enqueue_document_generation(cfg, sid, mode="conversation")
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE document_generation_jobs SET state='running' WHERE id=?", (job["id"],))
            self.assertEqual(recover_document_generation_jobs(cfg.storage.database_path), 1)
            recovered = get_document_generation_job(cfg.storage.database_path, job["id"])
            self.assertEqual(recovered["state"], "retry_wait")

    def test_legacy_checkpoint_prune_is_bounded_and_dry_runnable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            self._completed_batch(cfg, batch_id="legacy")
            with connection(cfg.storage.database_path) as con:
                archive_id = int(con.execute("SELECT id FROM session_audio_archives LIMIT 1").fetchone()[0])
                con.execute(
                    """INSERT INTO batch_transcription_chunks(
                           batch_transcription_id,archive_id,clip_start_ms,clip_end_ms,segments_json,warnings_json,
                           cluster_state_json,processing_seconds,stt_engine,completed_at
                       ) VALUES ('legacy',?,1000,2000,'[]','[]',?,0.1,'fake',?)""",
                    (archive_id, '{"legacy":"' + ('y' * 2048) + '"}', "2026-10-19T10:02:00+02:00"),
                )
            dry = prune_completed_batch_checkpoints(cfg.storage.database_path, limit=1, dry_run=True)
            self.assertEqual(dry["selected"], 1)
            self.assertEqual(dry["deleted"], 0)
            self.assertEqual(dry["completed_checkpoints_remaining"], 1)
            done = prune_completed_batch_checkpoints(cfg.storage.database_path, limit=1, dry_run=False)
            self.assertEqual(done["deleted"], 1)
            self.assertEqual(done["completed_checkpoints_remaining"], 0)

    def test_batch_completion_prunes_checkpoint_and_enqueues_missing_docs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._completed_batch(cfg)
            with read_connection(cfg.storage.database_path) as con:
                chunks = int(con.execute("SELECT count(*) FROM batch_transcription_chunks").fetchone()[0])
                marker = con.execute(
                    "SELECT post_documents_requested_at FROM batch_transcriptions WHERE id='b1'"
                ).fetchone()[0]
            self.assertEqual(chunks, 0)
            self.assertTrue(marker)
            # Une ligne historique migrée (marqueur NULL) ne doit pas déclencher un backfill massif.
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE batch_transcriptions SET post_documents_requested_at=NULL WHERE id='b1'")
            self.assertEqual(enqueue_missing_batch_documents(cfg), [])
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE batch_transcriptions SET post_documents_requested_at=? WHERE id='b1'", (marker,))
            jobs = enqueue_missing_batch_documents(cfg)
            self.assertEqual({j["mode"] for j in jobs}, {"conversation", "summary"})
            for _ in range(2):
                with patch("ambient_transcriber.documents.provider_client", return_value=_FakeChatClient()):
                    result = run_one_pending_document_job(cfg)
                self.assertEqual(result["state"], "completed")
            docs = list_session_documents(cfg.storage.database_path, sid)
            self.assertEqual({d["mode"] for d in docs if d["mode"] in {"conversation", "summary"}}, {"conversation", "summary"})
            # Réconciliation idempotente : aucun nouveau job si les documents existent.
            self.assertEqual(enqueue_missing_batch_documents(cfg), [])


if __name__ == "__main__":
    unittest.main()
