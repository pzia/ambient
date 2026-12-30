from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.batch import enqueue_all_closed_sessions, enqueue_session_batch
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import (
    claim_batch_transcription,
    close_session,
    connection,
    create_session,
    create_session_audio_archive,
    get_batch_transcription,
    initialize_database,
    list_batch_transcriptions,
    now_iso,
    recover_incomplete_batch_transcriptions,
    update_session_audio_archive,
)


class V133BatchRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "db.sqlite3"
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.db
        self.cfg.storage.hot_root = self.root
        self.cfg.storage.data_root = self.root
        self.cfg.storage.archive_root = self.root
        self.cfg.audio.temp_root = self.root / "tmp"
        self.cfg.batch.enabled = True
        self.cfg.batch.auto_enqueue_closed_sessions = True
        self.cfg.batch.auto_reprocess_completed_sessions = False
        initialize_database(self.db)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _session(self) -> int:
        sid = create_session(
            self.db,
            origin="live_capture",
            started_at="2026-09-08T20:00:00+02:00",
            title="Recovery",
        )
        close_session(self.db, sid, ended_at="2026-09-08T20:00:02+02:00")
        wav = self.root / f"s{sid}.wav"
        with wave.open(str(wav), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\0\0" * 16000)
        archive_id = create_session_audio_archive(
            self.db,
            session_id=sid,
            stream_id=None,
            source_kind="microphone",
            source_node="mic",
            audio_path=str(wav),
            started_at="2026-09-08T20:00:00+02:00",
        )
        update_session_audio_archive(
            self.db,
            archive_id,
            ended_at="2026-09-08T20:00:01+02:00",
            duration_ms=1000,
            size_bytes=wav.stat().st_size,
            state="retained",
        )
        return sid

    def test_running_batch_is_recovered_on_same_row_and_recovery_is_idempotent(self) -> None:
        sid = self._session()
        item = enqueue_session_batch(self.cfg, sid)
        claimed = claim_batch_transcription(self.db)
        self.assertEqual(claimed["id"], item["id"])
        self.assertEqual(claimed["state"], "running")

        first = recover_incomplete_batch_transcriptions(self.db)
        self.assertEqual(first["recovered_batch_ids"], [item["id"]])
        recovered = get_batch_transcription(self.db, str(item["id"]))
        self.assertEqual(recovered["state"], "pending")
        self.assertEqual(int(recovered["recovered_after_restart"]), 1)
        self.assertEqual(int(recovered["recovery_count"]), 1)
        self.assertIsNotNone(recovered["recovered_at"])

        second = recover_incomplete_batch_transcriptions(self.db)
        self.assertEqual(second["recovered_count"], 0)
        again = get_batch_transcription(self.db, str(item["id"]))
        self.assertEqual(int(again["recovery_count"]), 1)
        self.assertEqual(len(list_batch_transcriptions(self.db, session_id=sid)), 1)

        reclaimed = claim_batch_transcription(self.db)
        self.assertEqual(reclaimed["id"], item["id"])
        self.assertEqual(reclaimed["state"], "running")

    def test_auto_enqueue_does_not_duplicate_active_batch_after_config_change(self) -> None:
        sid = self._session()
        item = enqueue_session_batch(self.cfg, sid)
        claim_batch_transcription(self.db)
        self.cfg.batch.stt.local_whisper.model = "different-model-after-restart"

        scan = enqueue_all_closed_sessions(self.cfg)
        self.assertEqual(scan["created_count"], 0)
        self.assertEqual(scan["skipped"][0]["reason"], "already_active")
        jobs = list_batch_transcriptions(self.db, session_id=sid)
        self.assertEqual([job["id"] for job in jobs], [item["id"]])

    def test_manual_force_creates_an_explicit_distinct_logical_version(self) -> None:
        sid = self._session()
        first = enqueue_session_batch(self.cfg, sid)
        forced = enqueue_session_batch(self.cfg, sid, force=True)
        self.assertNotEqual(first["id"], forced["id"])
        self.assertNotEqual(first["logical_key"], forced["logical_key"])
        self.assertEqual(len(list_batch_transcriptions(self.db, session_id=sid)), 2)

    def test_cancelling_job_is_finalized_during_recovery(self) -> None:
        sid = self._session()
        item = enqueue_session_batch(self.cfg, sid)
        claim_batch_transcription(self.db)
        with connection(self.db) as con:
            con.execute(
                "UPDATE batch_transcriptions SET state='cancelling',cancel_requested_at=?,updated_at=? WHERE id=?",
                (now_iso(), now_iso(), item["id"]),
            )
        result = recover_incomplete_batch_transcriptions(self.db)
        self.assertEqual(result["cancelled_batch_ids"], [item["id"]])
        self.assertEqual(get_batch_transcription(self.db, str(item["id"]))["state"], "cancelled")

    def test_schema_v22_and_active_batch_unique_index(self) -> None:
        info = initialize_database(self.db)
        self.assertEqual(info["schema_version"], 25)
        with connection(self.db) as con:
            cols = {row[1] for row in con.execute("PRAGMA table_info(batch_transcriptions)")}
            self.assertTrue({"recovered_after_restart", "recovery_count", "recovered_at"} <= cols)
            indexes = {row[1] for row in con.execute("PRAGMA index_list(batch_transcriptions)")}
            self.assertIn("idx_batch_transcriptions_active_work", indexes)

    def test_api_exposes_recovery_metadata(self) -> None:
        sid = self._session()
        item = enqueue_session_batch(self.cfg, sid)
        claim_batch_transcription(self.db)
        recover_incomplete_batch_transcriptions(self.db)
        response = ApiApplication(self.cfg).dispatch("GET", f"/api/v1/batch-transcriptions/{item['id']}")
        self.assertEqual(response.status, 200)
        self.assertEqual(int(response.body["recovered_after_restart"]), 1)
        self.assertEqual(int(response.body["recovery_count"]), 1)


if __name__ == "__main__":
    unittest.main()
