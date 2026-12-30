from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ambient_transcriber.storage import add_session_event, asr_stats, create_session, initialize_database


class ASRStatsTests(unittest.TestCase):
    def test_aggregates_persisted_asr_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            initialize_database(db)
            session = create_session(db, origin="live_capture", started_at=datetime.now(timezone.utc).isoformat())
            add_session_event(db, session_id=session, stream_id=None, event_type="asr_chunk_enqueued", detail={
                "flush_reason": "target", "fresh_duration_ms": 18000, "input_duration_ms": 18000,
                "vad_region_count": 4, "leading_overlap_ms": 0, "buffer_wait_ms": 2000,
            })
            add_session_event(db, session_id=session, stream_id=None, event_type="asr_chunk_enqueued", detail={
                "flush_reason": "idle", "fresh_duration_ms": 10000, "input_duration_ms": 12000,
                "vad_region_count": 2, "leading_overlap_ms": 2000, "buffer_wait_ms": 1500,
            })
            add_session_event(db, session_id=session, stream_id=None, event_type="asr_chunk_transcribed", detail={
                "provider_latency_ms": 2400, "realtime_factor": 0.2,
            })
            stats = asr_stats(db, session_id=session)
            self.assertEqual(stats["enqueued_chunks"], 2)
            self.assertEqual(stats["completed_chunks"], 1)
            self.assertEqual(stats["avg_fresh_duration_seconds"], 14.0)
            self.assertEqual(stats["avg_input_duration_seconds"], 15.0)
            self.assertEqual(stats["avg_vad_regions_per_chunk"], 3.0)
            self.assertEqual(stats["avg_leading_overlap_ms"], 1000.0)
            self.assertEqual(stats["avg_provider_latency_ms"], 2400.0)
            self.assertEqual(stats["flush_reasons"], {"target": 1, "idle": 1})


if __name__ == "__main__":
    unittest.main()
