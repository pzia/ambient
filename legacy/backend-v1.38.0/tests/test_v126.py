from __future__ import annotations

import tempfile
import unittest
import wave
import sqlite3
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.batch import batch_window_open, enqueue_all_closed_sessions, enqueue_session_batch, execute_batch_transcription
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import (
    active_session_retention_protections,
    close_session,
    connection,
    create_session,
    create_session_audio_archive,
    get_batch_transcription,
    initialize_database,
    list_batch_transcriptions,
    list_session_documents,
    update_session_audio_archive,
    _migrate_constrained_tables_v19,
)


class _FakeBatchBackend:
    def ready(self):
        return True

    def engine_name(self):
        return "local_whisper:faster-whisper:small-test"

    def transcribe(self, audio_path: Path, **kwargs):
        return {
            "text": "Bonjour monde",
            "segments": [
                {
                    "start": 0.0,
                    "end": 2.0,
                    "text": "Bonjour monde",
                    "avg_logprob": -0.1,
                    "no_speech_prob": 0.0,
                    "words": [
                        {"start": 0.0, "end": 1.0, "word": " Bonjour", "probability": 0.99},
                        {"start": 1.0, "end": 2.0, "word": " monde", "probability": 0.99},
                    ],
                }
            ],
        }


class BatchV126Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "db.sqlite3"
        self.wav = self.root / "session.wav"
        with wave.open(str(self.wav), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(b"\0\0" * (16000 * 3))
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.db
        self.cfg.speaker.enabled = False
        initialize_database(self.db)
        self.session_id = create_session(
            self.db,
            origin="live_capture",
            started_at="2026-09-06T10:00:00+02:00",
            title="Réunion batch",
        )
        archive_id = create_session_audio_archive(
            self.db,
            session_id=self.session_id,
            stream_id=None,
            source_kind="microphone",
            source_node="mic-test",
            audio_path=str(self.wav),
            started_at="2026-09-06T10:00:00+02:00",
        )
        update_session_audio_archive(
            self.db,
            archive_id,
            ended_at="2026-09-06T10:00:03+02:00",
            duration_ms=3000,
            size_bytes=self.wav.stat().st_size,
            state="retained",
        )
        close_session(self.db, self.session_id, ended_at="2026-09-06T10:00:03+02:00")

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_window_crosses_midnight(self):
        self.assertEqual(self.cfg.batch.windows, ["22:00-04:00"])
        self.assertTrue(batch_window_open(self.cfg, datetime(2026, 9, 6, 23, 0).astimezone()))
        self.assertTrue(batch_window_open(self.cfg, datetime(2026, 9, 7, 3, 59).astimezone()))
        self.assertFalse(batch_window_open(self.cfg, datetime(2026, 9, 6, 12, 0).astimezone()))

    def test_enqueue_is_idempotent_and_protects_audio(self):
        first = enqueue_session_batch(self.cfg, self.session_id)
        second = enqueue_session_batch(self.cfg, self.session_id)
        self.assertFalse(first["reused"])
        self.assertTrue(second["reused"])
        self.assertEqual(first["id"], second["id"])
        protections = active_session_retention_protections(self.db, self.session_id)
        self.assertTrue(any(str(x.get("reason", "")).startswith("batch-transcription:") for x in protections))

    def test_force_keeps_multiple_batch_versions(self):
        enqueue_session_batch(self.cfg, self.session_id)
        enqueue_session_batch(self.cfg, self.session_id, force=True)
        self.assertEqual(len(list_batch_transcriptions(self.db, self.session_id)), 2)

    def test_batch_result_is_independent_and_published_as_document(self):
        # Une transcription live existe déjà et ne doit jamais être remplacée.
        with connection(self.db) as con:
            con.execute(
                """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,raw_text,final_text,created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (self.session_id, 0, 1000, "microphone", "texte live", "texte live", "2026-09-06T10:00:01+02:00"),
            )
        job = enqueue_session_batch(self.cfg, self.session_id)
        with patch("ambient_transcriber.batch.create_stt_backend", return_value=_FakeBatchBackend()):
            result = execute_batch_transcription(self.cfg, str(job["id"]))
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["segment_count"], 1)

        stored = get_batch_transcription(self.db, str(job["id"]), include_segments=True)
        self.assertEqual(stored["segments"][0]["text"], "Bonjour monde")
        with connection(self.db) as con:
            live = con.execute("SELECT final_text FROM segments WHERE session_id=?", (self.session_id,)).fetchall()
        self.assertEqual([x[0] for x in live], ["texte live"])

        docs = list_session_documents(self.db, self.session_id)
        self.assertEqual(docs[0]["mode"], "batch_transcript")
        self.assertTrue(str(docs[0]["filename"]).endswith(".md"))
        self.assertEqual(docs[0]["batch_transcription_id"], job["id"])
        self.assertFalse(active_session_retention_protections(self.db, self.session_id))

    def test_documents_api_lists_and_downloads_batch_markdown(self):
        job = enqueue_session_batch(self.cfg, self.session_id)
        with patch("ambient_transcriber.batch.create_stt_backend", return_value=_FakeBatchBackend()):
            execute_batch_transcription(self.cfg, str(job["id"]))
        app = ApiApplication(self.cfg)
        listing = app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/documents")
        self.assertEqual(listing.status, 200)
        doc = listing.body["items"][0]
        self.assertEqual(doc["mode"], "batch_transcript")
        self.assertEqual(doc["download_url"], f"/api/v1/session-documents/{doc['id']}/download")
        download = app.dispatch("GET", doc["download_url"])
        self.assertEqual(download.status, 200)
        self.assertTrue(download.headers["Content-Type"].startswith("text/markdown"))
        self.assertIn("Bonjour monde", download.body)

    def test_batch_api_enqueue_and_status(self):
        app = ApiApplication(self.cfg)
        status = app.dispatch("GET", "/api/v1/batch/status")
        self.assertEqual(status.status, 200)
        self.assertIn("window_open", status.body)
        queued = app.dispatch("POST", f"/api/v1/sessions/{self.session_id}/batch-transcriptions", {})
        self.assertEqual(queued.status, 202)
        items = app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/batch-transcriptions")
        self.assertEqual(items.status, 200)
        self.assertEqual(len(items.body["items"]), 1)

    def test_enqueue_all_reaches_closed_sessions(self):
        result = enqueue_all_closed_sessions(self.cfg)
        self.assertEqual(result["created_count"], 1)
        self.assertEqual(result["created"][0]["session_id"], self.session_id)

    def test_v18_document_table_migrates_without_losing_history(self):
        con = sqlite3.connect(self.db)
        try:
            con.execute("PRAGMA foreign_keys=OFF")
            con.execute("DROP INDEX IF EXISTS idx_documents_session")
            con.execute("ALTER TABLE session_documents RENAME TO session_documents_v19_test")
            con.execute("""
                CREATE TABLE session_documents (
                    id INTEGER PRIMARY KEY,
                    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    mode TEXT NOT NULL CHECK(mode IN ('conversation','summary')),
                    markdown TEXT NOT NULL, provider_name TEXT NOT NULL, model TEXT NOT NULL,
                    prompt_text TEXT NOT NULL, prompt_hash TEXT NOT NULL, source_hash TEXT NOT NULL,
                    attachment_ids_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
                )
            """)
            con.execute("""INSERT INTO session_documents(
                id,session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,source_hash,attachment_ids_json,created_at
            ) VALUES (1,?,'summary','# ancien','main','m','','p','s','[]','2026-09-06T10:00:04+02:00')""", (self.session_id,))
            con.execute("DROP TABLE session_documents_v19_test")
            _migrate_constrained_tables_v19(con)
            con.commit()
            old = con.execute("SELECT mode,markdown,filename,batch_transcription_id FROM session_documents WHERE id=1").fetchone()
            self.assertEqual(old, ('summary', '# ancien', None, None))
            con.execute("""INSERT INTO session_documents(
                session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,source_hash,attachment_ids_json,filename,batch_transcription_id,created_at
            ) VALUES (?,'batch_transcript','# batch','batch:local_whisper','small','','p2','s2','[]','batch.md','b1','2026-09-06T23:00:00+02:00')""", (self.session_id,))
            con.commit()
        finally:
            con.close()

    def test_openapi_contract_exposes_batch_and_markdown_download(self):
        from ambient_transcriber.api import _openapi_spec
        spec = _openapi_spec()
        self.assertEqual(spec["info"]["version"], "1.29.0")
        self.assertIn("/api/v1/batch/status", spec["paths"])
        self.assertIn("/api/v1/batch/enqueue", spec["paths"])
        self.assertIn("/api/v1/sessions/{session_id}/batch-transcriptions", spec["paths"])
        self.assertIn("/api/v1/session-documents/{document_id}/download", spec["paths"])
        modes = spec["components"]["schemas"]["SessionDocument"]["properties"]["mode"]["enum"]
        self.assertIn("batch_transcript", modes)


if __name__ == "__main__":
    unittest.main()
