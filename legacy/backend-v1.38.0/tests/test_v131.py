from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.api_domain import paginated_transcript
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import connection, create_session, initialize_database, now_iso


class V131Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "db.sqlite3"
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.db
        initialize_database(self.db)
        self.sid = create_session(self.db, origin="live_capture", started_at="2026-09-08T20:00:00+02:00", title="long")
        rows = [
            (0, 500, "S1", "un"),
            (600, 1000, "S1", "deux"),
            (1200, 1500, "S2", "trois"),
            (1600, 1900, "S2", "quatre"),
            (2000, 2300, "S2", "cinq"),
            (5000, 5400, "S1", "six"),
        ]
        with connection(self.db) as con:
            for start, end, cluster, text in rows:
                con.execute(
                    """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,speaker_cluster,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (self.sid, start, end, "microphone", "mic", text, text, cluster, now_iso()),
                )

    def tearDown(self):
        self.tmp.cleanup()

    def test_cursor_utterances_preserve_logical_boundaries(self):
        p1 = paginated_transcript(self.db, self.sid, view="utterances", limit=1, max_gap_ms=1600)
        self.assertEqual(p1["items"][0]["text"], "un deux")
        self.assertEqual(len(p1["items"][0]["segment_ids"]), 2)
        self.assertTrue(p1["page"]["has_more"])

        p2 = paginated_transcript(self.db, self.sid, view="utterances", limit=1, cursor=p1["page"]["next_cursor"], max_gap_ms=1600)
        self.assertEqual(p2["items"][0]["text"], "trois quatre cinq")
        self.assertEqual(len(p2["items"][0]["segment_ids"]), 3)
        self.assertTrue(p2["page"]["has_more"])

        p3 = paginated_transcript(self.db, self.sid, view="utterances", limit=1, cursor=p2["page"]["next_cursor"], max_gap_ms=1600)
        self.assertEqual(p3["items"][0]["text"], "six")
        self.assertFalse(p3["page"]["has_more"])
        self.assertIsNone(p3["page"]["next_cursor"])

    def test_segment_page_does_not_use_get_session(self):
        with patch("ambient_transcriber.api_domain.get_session", side_effect=AssertionError("full session load")):
            page = paginated_transcript(self.db, self.sid, view="segments", limit=2)
        self.assertEqual([x["text"] for x in page["items"]], ["un", "deux"])
        self.assertTrue(page["page"]["has_more"])

    def test_api_transcript_is_additive_and_cursor_is_opaque(self):
        app = ApiApplication(self.cfg)
        legacy = app.dispatch("GET", f"/api/v1/sessions/{self.sid}/transcript?view=segments")
        self.assertEqual(legacy.status, 200)
        self.assertEqual(len(legacy.body["items"]), 6)
        self.assertNotIn("page", legacy.body)

        first = app.dispatch("GET", f"/api/v1/sessions/{self.sid}/transcript?view=segments&limit=2")
        self.assertEqual(first.status, 200)
        self.assertEqual(first.body["page"]["limit"], 2)
        cursor = first.body["page"]["next_cursor"]
        self.assertIsInstance(cursor, str)
        second = app.dispatch("GET", f"/api/v1/sessions/{self.sid}/transcript?view=segments&limit=2&cursor={cursor}")
        self.assertEqual([x["text"] for x in second.body["items"]], ["trois", "quatre"])

        bad = app.dispatch("GET", f"/api/v1/sessions/{self.sid}/transcript?view=utterances&limit=2&cursor={cursor}")
        self.assertEqual(bad.status, 400)
        self.assertEqual(bad.body["error"]["code"], "invalid_transcript_cursor")

    def test_search_has_real_offset_pagination(self):
        app = ApiApplication(self.cfg)
        p1 = app.dispatch("GET", "/api/v1/search?q=un%20OR%20deux%20OR%20trois%20OR%20quatre%20OR%20cinq%20OR%20six&limit=2&offset=0")
        self.assertEqual(p1.status, 200)
        self.assertEqual(p1.body["page"]["limit"], 2)
        self.assertEqual(p1.body["page"]["offset"], 0)
        self.assertGreaterEqual(p1.body["page"]["total"], 2)
        p2 = app.dispatch("GET", "/api/v1/search?q=un%20OR%20deux%20OR%20trois%20OR%20quatre%20OR%20cinq%20OR%20six&limit=2&offset=2")
        self.assertEqual(p2.body["page"]["offset"], 2)
        self.assertNotEqual([x["id"] for x in p1.body["items"]], [x["id"] for x in p2.body["items"]])


    def test_api_benchmark_can_compare_full_and_first_page(self):
        from ambient_transcriber.api_performance import benchmark_api
        report = benchmark_api(self.cfg, endpoints=["/api/v1/health"], iterations=1, warmup=0, session_id=self.sid)
        targets = {x["target"] for x in report["endpoints"]}
        self.assertIn(f"/api/v1/sessions/{self.sid}/transcript?view=segments", targets)
        self.assertIn(f"/api/v1/sessions/{self.sid}/transcript?view=segments&limit=200", targets)

    def test_contract_current_api_has_cursor_page(self):
        spec = json.loads((Path(__file__).parents[1] / "contracts" / "openapi.json").read_text())
        self.assertEqual(spec["info"]["version"], "1.29.0")
        self.assertIn("CursorPage", spec["components"]["schemas"])
        params = spec["paths"]["/api/v1/sessions/{session_id}/transcript"]["get"]["parameters"]
        self.assertIn("cursor", {x.get("name") for x in params if x.get("name")})
        self.assertIn("limit", {x.get("name") for x in params if x.get("name")})


if __name__ == "__main__":
    unittest.main()
