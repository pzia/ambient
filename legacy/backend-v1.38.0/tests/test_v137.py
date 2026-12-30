from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.batch import _render_markdown
from ambient_transcriber.batch_cleanup import run_one_pending_batch_cleanup
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.daemon import DaemonState, SessionCoordinator
from ambient_transcriber.document_export import externalize_markdown
from ambient_transcriber.storage import (
    close_session,
    complete_batch_transcription,
    create_batch_transcription,
    create_session,
    delete_session_business,
    get_batch_transcription,
    initialize_database,
    list_session_documents,
    register_audio_stream,
)
from ambient_transcriber.streams import CaptureTarget


class _FakeChatClient:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []

    def chat_completion(self, **kwargs):
        self.calls.append(kwargs["messages"])
        content = kwargs["messages"][-1]["content"]
        fragment = content.split("A NETTOYER:\n", 1)[-1]
        return {"choices": [{"message": {"content": fragment.replace("euh ", "")}, "finish_reason": "stop"}]}


class V137Tests(unittest.TestCase):
    def test_config_loads_export_and_batch_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                """
[documents.export]
enabled = true
root = "/tmp/ambient-docs"
tree_pattern = "{YYYY}/{MM}"

[batch.transcript]
include_speakers = false

[batch.transcript_cleanup]
enabled = true
provider = "albert"
model = "model-x"
use_context_documents = true
max_input_tokens = 8192
""",
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertTrue(cfg.documents.export.enabled)
            self.assertEqual(cfg.documents.export.tree_pattern, "{YYYY}/{MM}")
            self.assertFalse(cfg.batch.transcript.include_speakers)
            self.assertEqual(cfg.batch.transcript_cleanup.provider, "albert")
            self.assertEqual(cfg.batch.transcript_cleanup.max_input_tokens, 8192)

    def test_external_document_is_atomic_replaced_and_survives_session_delete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            cfg.documents.export.enabled = True
            cfg.documents.export.root = str(Path(td) / "external")
            cfg.documents.export.tree_pattern = "{YYYY}/{MM}/{DD}"
            sid = create_session(
                cfg.storage.database_path,
                origin="live_capture",
                started_at="2026-09-14T10:00:00+02:00",
                title="Réunion",
            )
            first = externalize_markdown(cfg, sid, document_type="summary", markdown="# v1")
            second = externalize_markdown(cfg, sid, document_type="summary", markdown="# v2")
            target = Path(str(second["path"]))
            self.assertEqual(first["path"], second["path"])
            self.assertEqual(target.read_text(encoding="utf-8"), "# v2\n")
            close_session(cfg.storage.database_path, sid)
            delete_session_business(cfg.storage.database_path, sid)
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_text(encoding="utf-8"), "# v2\n")

    def test_batch_render_can_hide_speakers_without_losing_segments(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            initialize_database(cfg.storage.database_path)
            session = {"id": 1, "title": "Test"}
            segments = [
                {"started_at_ms": 0, "text": "Bonjour", "speaker_cluster": "S1"},
                {"started_at_ms": 1000, "text": "Salut", "speaker_cluster": "S2"},
            ]
            md = _render_markdown(session, {}, segments, "fake", cfg.storage.database_path, include_speakers=False)
            self.assertIn("Bonjour", md)
            self.assertIn("Salut", md)
            self.assertNotIn("S1", md)
            self.assertNotIn("S2", md)

    def test_batch_cleanup_keeps_raw_and_publishes_cleaned_with_context(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            cfg.batch.transcript_cleanup.enabled = True
            cfg.batch.transcript_cleanup.provider = "main"
            cfg.batch.transcript_cleanup.model = "cleaner"
            cfg.batch.transcript_cleanup.max_input_tokens = 4096
            cfg.batch.transcript_cleanup.max_completion_tokens = 512
            cfg.batch.transcript_cleanup.context_chars = 1000
            sid = create_session(
                cfg.storage.database_path,
                origin="live_capture",
                started_at="2026-09-14T10:00:00+02:00",
                title="Batch",
            )
            close_session(cfg.storage.database_path, sid)
            job = create_batch_transcription(
                cfg.storage.database_path,
                batch_id="b1",
                session_id=sid,
                backend="local_whisper",
                model="small",
                language="fr",
                config_hash="cfg",
                config={},
                source_hash="src",
                source={},
                retention_lease_id="lease-b1",
                retention_hours=1,
            )
            segments = [
                {"started_at_ms": i * 1000, "ended_at_ms": (i + 1) * 1000, "text": "euh " + ("mot " * 120), "speaker_cluster": f"S{1 + i % 2}"}
                for i in range(12)
            ]
            complete_batch_transcription(
                cfg.storage.database_path,
                batch_id=str(job["id"]),
                segments=segments,
                markdown="# Brut\n\neuh texte\n",
                filename="batch.md",
                engine_name="fake",
                warnings=[],
                cleanup_enabled=True,
            )
            client = _FakeChatClient()
            with patch("ambient_transcriber.batch_cleanup.provider_client", return_value=client), patch(
                "ambient_transcriber.batch_cleanup.enabled_attachment_context",
                return_value=([42], "Projet AMBIENT — Acronyme XYZ"),
            ):
                result = run_one_pending_batch_cleanup(cfg)
            self.assertIsNotNone(result)
            self.assertEqual(result["cleanup_state"], "completed")
            self.assertGreater(len(client.calls), 1, "le transcript long doit être traité en plusieurs blocs")
            self.assertIn("Projet AMBIENT", client.calls[0][-1]["content"])
            stored = get_batch_transcription(cfg.storage.database_path, "b1")
            self.assertEqual(stored["raw_markdown"], "# Brut\n\neuh texte\n")
            self.assertNotEqual(stored["raw_document_id"], stored["cleanup_document_id"])
            docs = list_session_documents(cfg.storage.database_path, sid)
            variants = {d["variant"] for d in docs if d["mode"] == "batch_transcript"}
            self.assertEqual(variants, {"raw", "cleaned"})


    def test_batch_cleanup_retry_keeps_completed_chunks(self) -> None:
        from ambient_transcriber.providers import ProviderError
        from ambient_transcriber.storage import connection

        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            cfg.batch.transcript_cleanup.enabled = True
            cfg.batch.transcript_cleanup.provider = "main"
            cfg.batch.transcript_cleanup.model = "cleaner"
            cfg.batch.transcript_cleanup.max_input_tokens = 4096
            cfg.batch.transcript_cleanup.max_completion_tokens = 512
            cfg.batch.transcript_cleanup.retry_initial_seconds = 1
            sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-14T10:00:00+02:00")
            close_session(cfg.storage.database_path, sid)
            create_batch_transcription(
                cfg.storage.database_path, batch_id="retry", session_id=sid, backend="local_whisper", model="small",
                language="fr", config_hash="cfg", config={}, source_hash="src", source={},
                retention_lease_id="lease-retry", retention_hours=1,
            )
            segments = [
                {"started_at_ms": i * 1000, "ended_at_ms": (i + 1) * 1000, "text": "mot " * 180, "speaker_cluster": "S1"}
                for i in range(10)
            ]
            complete_batch_transcription(
                cfg.storage.database_path, batch_id="retry", segments=segments, markdown="# Brut\n", filename="batch.md",
                engine_name="fake", warnings=[], cleanup_enabled=True,
            )

            class FailSecond(_FakeChatClient):
                def chat_completion(self, **kwargs):
                    if len(self.calls) == 1:
                        self.calls.append(kwargs["messages"])
                        raise ProviderError("temporarily unavailable", kind="network")
                    return super().chat_completion(**kwargs)

            first_client = FailSecond()
            with patch("ambient_transcriber.batch_cleanup.provider_client", return_value=first_client):
                first = run_one_pending_batch_cleanup(cfg)
            self.assertEqual(first["cleanup_state"], "pending")
            pending = get_batch_transcription(cfg.storage.database_path, "retry", include_cleanup_progress=True)
            outputs = dict((pending.get("cleanup_progress") or {}).get("outputs") or {})
            self.assertEqual(len(outputs), 1)
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE batch_transcriptions SET cleanup_next_attempt_at=NULL WHERE id='retry'")

            second_client = _FakeChatClient()
            with patch("ambient_transcriber.batch_cleanup.provider_client", return_value=second_client):
                second = run_one_pending_batch_cleanup(cfg)
            self.assertEqual(second["cleanup_state"], "completed")
            # Le premier bloc était déjà persisté et n'est pas rappelé au LLM.
            self.assertGreater(len(second_client.calls), 0)
            final = get_batch_transcription(cfg.storage.database_path, "retry")
            self.assertEqual(final["cleanup_state"], "completed")

    def test_real_wall_clock_gap_creates_new_session_after_suspend_like_gap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            cfg.daemon.session_idle_close_seconds = 900
            state = DaemonState()
            coord = SessionCoordinator(cfg, state)
            target = CaptureTarget(
                key="input:dev", capture_source="dev", endpoint_name="dev", kind="microphone",
                direction="input", device_key="dev", device_label="dev", default=True,
                reasons=("default-input",), client_stream_ids=("1",), applications=("Meet",), properties={},
            )
            stream_id = register_audio_stream(
                cfg.storage.database_path, stream_key="s1", endpoint_key=target.key,
                device_key=target.device_key, device_label=target.device_label, direction=target.direction,
                kind=target.kind, node_name=target.endpoint_name, reasons=target.reasons, applications=target.applications,
            )
            t0 = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)
            first = coord.touch(target, stream_id, t0)
            same = coord.touch(target, stream_id, t0 + timedelta(seconds=899))
            self.assertEqual(first, same)
            with patch("ambient_transcriber.daemon_sessions.prune_ghost_sessions", return_value=0):
                second = coord.touch(target, stream_id, t0 + timedelta(seconds=1801))
            self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
