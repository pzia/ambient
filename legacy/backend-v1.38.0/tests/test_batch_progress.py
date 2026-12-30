from __future__ import annotations

import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.batch import BatchYield, enqueue_session_batch, execute_batch_transcription, run_one_pending_batch
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import (
    claim_batch_transcription,
    close_session,
    connection,
    create_session,
    create_session_audio_archive,
    get_batch_transcription,
    initialize_database,
    list_batch_chunk_checkpoints,
    recover_incomplete_batch_transcriptions,
    update_session_audio_archive,
)


class _ProgressBackend:
    def __init__(self) -> None:
        self.calls = 0

    def ready(self) -> bool:
        return True

    def engine_name(self) -> str:
        return "local_whisper:test-progress"

    def transcribe(self, audio_path: Path, **kwargs):
        self.calls += 1
        time.sleep(0.005)
        return {"text": f"chunk {self.calls}", "segments": [{"start": 0.0, "end": 1.0, "text": f"chunk {self.calls}"}]}


class BatchProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "db.sqlite3"
        self.wav = self.root / "long.wav"
        with wave.open(str(self.wav), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(b"\0\0" * (16000 * 65))
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.db
        self.cfg.speaker.enabled = False
        self.cfg.batch.enabled = True
        self.cfg.batch.chunk_seconds = 30
        initialize_database(self.db)
        self.sid = create_session(self.db, origin="live_capture", started_at="2026-09-09T10:00:00+02:00")
        aid = create_session_audio_archive(
            self.db, session_id=self.sid, stream_id=None, source_kind="microphone", source_node="mic",
            audio_path=str(self.wav), started_at="2026-09-09T10:00:00+02:00",
        )
        update_session_audio_archive(
            self.db, aid, ended_at="2026-09-09T10:01:05+02:00", duration_ms=65000,
            size_bytes=self.wav.stat().st_size, state="retained",
        )
        close_session(self.db, self.sid, ended_at="2026-09-09T10:01:05+02:00")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_schema_v23_has_progress_and_checkpoint_storage(self) -> None:
        self.assertEqual(initialize_database(self.db)["schema_version"], 25)
        with connection(self.db) as con:
            cols = {row[1] for row in con.execute("PRAGMA table_info(batch_transcriptions)")}
            self.assertTrue({
                "progress", "audio_total_seconds", "audio_processed_seconds", "audio_remaining_seconds",
                "eta_seconds", "current_chunk", "chunk_count", "effective_rtf", "processing_elapsed_seconds",
            } <= cols)
            self.assertIsNotNone(con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='batch_transcription_chunks'"
            ).fetchone())

    def test_progress_survives_restart_and_completed_chunks_are_not_reprocessed(self) -> None:
        queued = enqueue_session_batch(self.cfg, self.sid)
        self.assertEqual(queued["progress"], 0.0)
        self.assertEqual(queued["audio_total_seconds"], 65.0)
        self.assertEqual(queued["chunk_count"], 3)
        claimed = claim_batch_transcription(self.db)
        self.assertEqual(claimed["id"], queued["id"])

        first_backend = _ProgressBackend()
        with patch("ambient_transcriber.batch.create_stt_backend", return_value=first_backend):
            with self.assertRaises(BatchYield):
                execute_batch_transcription(
                    self.cfg, queued["id"], should_yield=lambda: first_backend.calls >= 1
                )
        self.assertEqual(first_backend.calls, 1)
        partial = get_batch_transcription(self.db, queued["id"])
        self.assertAlmostEqual(partial["progress"], 30.0 / 65.0, places=6)
        self.assertEqual(partial["audio_processed_seconds"], 30.0)
        self.assertEqual(partial["current_chunk"], 1)
        self.assertEqual(len(list_batch_chunk_checkpoints(self.db, queued["id"])), 1)

        recovery = recover_incomplete_batch_transcriptions(self.db)
        self.assertEqual(recovery["recovered_batch_ids"], [queued["id"]])
        recovered = get_batch_transcription(self.db, queued["id"])
        self.assertAlmostEqual(recovered["progress"], partial["progress"], places=6)

        second_backend = _ProgressBackend()
        with patch("ambient_transcriber.batch.create_stt_backend", return_value=second_backend):
            result = run_one_pending_batch(self.cfg)
        self.assertEqual(second_backend.calls, 2, "le chunk checkpointé ne doit pas être retraité")
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["progress"], 1.0)
        self.assertEqual(result["audio_processed_seconds"], 65.0)
        self.assertEqual(result["audio_remaining_seconds"], 0.0)
        self.assertEqual(result["eta_seconds"], 0)
        self.assertEqual(result["current_chunk"], 3)

    def test_api_exposes_backend_progress_without_ui_estimation(self) -> None:
        queued = enqueue_session_batch(self.cfg, self.sid)
        app = ApiApplication(self.cfg)
        detail = app.dispatch("GET", f"/api/v1/batch-transcriptions/{queued['id']}")
        self.assertEqual(detail.status, 200)
        for key in ("progress", "audio_total_seconds", "audio_processed_seconds", "audio_remaining_seconds", "eta_seconds", "current_chunk", "chunk_count", "effective_rtf"):
            self.assertIn(key, detail.body)
        status = app.dispatch("GET", "/api/v1/batch/status")
        self.assertEqual(status.status, 200)
        self.assertEqual(status.body["recent"][0]["id"], queued["id"])
        self.assertIn("progress", status.body["recent"][0])


if __name__ == "__main__":
    unittest.main()
