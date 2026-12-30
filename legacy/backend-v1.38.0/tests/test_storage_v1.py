from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ambient_transcriber.storage import (
    claim_job, create_session, enqueue_audio_job, fail_job, finish_job, get_session,
    initialize_database, insert_transcription, queue_stats, recover_incomplete_jobs,
    search_segments,
)


class StorageV1Tests(unittest.TestCase):
    def test_jobs_transcript_search_and_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            info = initialize_database(db)
            self.assertEqual(info["schema_version"], 25)
            started = datetime.now(timezone.utc).isoformat()
            session = create_session(db, origin="live_capture", started_at=started)
            job_id = enqueue_audio_job(db, session_id=session, payload={"audio_path": "/tmp/a.wav"})
            job = claim_job(db)
            self.assertEqual(job["id"], job_id)
            self.assertEqual(queue_stats(db).get("running"), 1)
            self.assertEqual(recover_incomplete_jobs(db), 1)
            job = claim_job(db)
            self.assertEqual(job["id"], job_id)
            state = fail_job(db, job_id, "temporary", max_attempts=3)
            self.assertEqual(state, "pending")
            job = claim_job(db)
            finish_job(db, job_id)
            self.assertEqual(queue_stats(db).get("done"), 1)
            ids = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="test",
                capture_started_at=started,
                payload={"segments": [{"text": "Bonjour projet Orion", "start": 0.1, "end": 1.0, "speaker": "SPEAKER_00"}]},
                stt_engine="test",
            )
            self.assertEqual(len(ids), 1)
            detail = get_session(db, session)
            self.assertEqual(detail["segments"][0]["session_speaker"], "SPEAKER_00")
            matches = search_segments(db, "Orion")
            self.assertEqual(len(matches), 1)


if __name__ == "__main__":
    unittest.main()
