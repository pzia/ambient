from __future__ import annotations

import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ambient_transcriber.config import AppConfig
from ambient_transcriber.daemon import cleanup_spool
from ambient_transcriber.storage import (
    claim_job, connection, create_session, enqueue_audio_job,
    expire_jobs_detailed, initialize_database,
)


class V191TimestampSafetyTests(unittest.TestCase):
    def _setup(self):
        td = tempfile.TemporaryDirectory()
        root = Path(td.name)
        cfg = AppConfig()
        cfg.storage.database_path = root / "data/db.sqlite3"
        cfg.audio.temp_root = root / "runtime"
        cfg.audio.max_temp_age_minutes = 1
        initialize_database(cfg.storage.database_path)
        sid = create_session(
            cfg.storage.database_path,
            origin="live_capture",
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        return td, cfg, sid

    def test_future_utc_expiry_is_not_expired_or_deleted_from_local_timezone(self):
        td, cfg, sid = self._setup()
        try:
            spool = cfg.audio.temp_root / "spool"
            spool.mkdir(parents=True)
            owned = spool / "owned.wav"
            owned.write_bytes(b"x")
            old = time.time() - 3600
            os.utime(owned, (old, old))
            expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            jid = enqueue_audio_job(
                cfg.storage.database_path,
                session_id=sid,
                payload={"audio_path": str(owned)},
                expires_at=expires,
            )
            self.assertEqual(expire_jobs_detailed(cfg.storage.database_path), [])
            cleanup_spool(cfg)
            self.assertTrue(owned.exists())
            with connection(cfg.storage.database_path) as con:
                state = con.execute("SELECT state FROM processing_jobs WHERE id=?", (jid,)).fetchone()[0]
            self.assertEqual(state, "pending")
        finally:
            td.cleanup()

    def test_expired_utc_job_is_not_claimed(self):
        td, cfg, sid = self._setup()
        try:
            expires = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            enqueue_audio_job(
                cfg.storage.database_path,
                session_id=sid,
                payload={"audio_path": "/tmp/nope.wav"},
                expires_at=expires,
            )
            self.assertIsNone(claim_job(cfg.storage.database_path))
        finally:
            td.cleanup()

    def test_future_retry_with_colon_offset_is_not_claimed(self):
        td, cfg, sid = self._setup()
        try:
            expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            jid = enqueue_audio_job(
                cfg.storage.database_path,
                session_id=sid,
                payload={"audio_path": "/tmp/nope.wav"},
                expires_at=expires,
            )
            future = (datetime.now().astimezone() + timedelta(minutes=5)).isoformat(timespec="seconds")
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE processing_jobs SET next_attempt_at=? WHERE id=?", (future, jid))
            self.assertIsNone(claim_job(cfg.storage.database_path))
        finally:
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
