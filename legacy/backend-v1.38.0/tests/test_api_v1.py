from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ambient_transcriber.api import API_VERSION, ApiApplication, _openapi_spec
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import add_speaker_embedding, connection, create_session, create_speaker_profile, initialize_database


class ApiV1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "api.sqlite3"
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.db
        initialize_database(self.db)
        self.session_id = create_session(self.db, origin="live_capture", started_at="2026-08-14T10:00:00+02:00", title="Réunion test")
        with connection(self.db) as con:
            con.execute(
                """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,refined_text,stt_engine,session_speaker,speaker_cluster,speaker_cluster_confidence,speaker_cluster_reason,revision,is_duplicate,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (self.session_id, 1000, 2200, "microphone", "mic-a", "Bonjour", "Bonjour", "Bonjour.", "whisper", "chunk_1:SPEAKER_00", "S1", .9, "test", 1, 0, "2026-08-14T10:00:02+02:00"),
            )
            con.execute(
                """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,refined_text,stt_engine,session_speaker,speaker_cluster,speaker_cluster_confidence,speaker_cluster_reason,revision,is_duplicate,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (self.session_id, 2500, 3500, "microphone", "mic-a", "Comment allez-vous", "Comment allez-vous ?", None, "whisper", "chunk_2:SPEAKER_00", "S1", .8, "test", 1, 0, "2026-08-14T10:00:03+02:00"),
            )
        self.app = ApiApplication(self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def test_health_has_versions(self):
        r = self.app.dispatch("GET", "/api/v1/health")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["api_version"], API_VERSION)

    def test_sessions_are_paginated(self):
        r = self.app.dispatch("GET", "/api/v1/sessions?limit=10&offset=0")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["page"]["total"], 1)
        self.assertEqual(r.body["items"][0]["title"], "Réunion test")

    def test_transcript_utterances_consolidates_adjacent_segments(self):
        r = self.app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/transcript?view=utterances")
        self.assertEqual(r.status, 200)
        self.assertEqual(len(r.body["items"]), 1)
        self.assertEqual(r.body["items"][0]["segment_ids"], [1, 2])
        self.assertEqual(r.body["items"][0]["text"], "Bonjour. Comment allez-vous ?")

    def test_transcript_segments_preserves_machine_levels(self):
        r = self.app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/transcript?view=segments")
        self.assertEqual(r.body["items"][0]["raw_text"], "Bonjour")
        self.assertEqual(r.body["items"][0]["refined_text"], "Bonjour.")
        self.assertEqual(r.body["items"][0]["speaker_cluster"], "S1")

    def test_session_rename(self):
        r = self.app.dispatch("PATCH", f"/api/v1/sessions/{self.session_id}", {"title": "Nouveau titre"})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["title"], "Nouveau titre")

    def test_speaker_match_assigns_whole_cluster(self):
        profile = create_speaker_profile(self.db, display_name="Alexandre", status="confirmed")
        r = self.app.dispatch("POST", f"/api/v1/sessions/{self.session_id}/speaker-matches", {"speaker_cluster": "S1", "profile_id": profile})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["updated_segments"], 2)
        t = self.app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/transcript?view=segments")
        self.assertTrue(all(x["speaker_profile_id"] == profile for x in t.body["items"]))
        self.assertTrue(all(x["speaker_match_method"] == "user-confirmed" for x in t.body["items"]))


    def test_speaker_match_rehomes_voiceprints(self):
        old_profile = create_speaker_profile(self.db, status="unknown")
        target_profile = create_speaker_profile(self.db, display_name="Alexandre", status="confirmed")
        with connection(self.db) as con:
            con.execute("UPDATE segments SET speaker_profile_id=? WHERE id=1", (old_profile,))
        add_speaker_embedding(self.db, profile_id=old_profile, embedding=b"[0.1,0.2]", model="test", quality=.8, source_kind="microphone", segment_id=1, session_id=self.session_id, raw_speaker="chunk_1:SPEAKER_00", duration_seconds=1.2)
        r = self.app.dispatch("POST", f"/api/v1/sessions/{self.session_id}/speaker-matches", {"speaker_cluster": "S1", "profile_id": target_profile})
        self.assertEqual(r.status, 200)
        with connection(self.db) as con:
            owner = con.execute("SELECT speaker_profile_id FROM speaker_embeddings WHERE segment_id=1").fetchone()[0]
        self.assertEqual(owner, target_profile)


    def test_speaker_unidentify_is_idempotent_and_preserves_profile(self):
        profile = create_speaker_profile(self.db, display_name="Alexandre", status="confirmed")
        assigned = self.app.dispatch(
            "POST", f"/api/v1/sessions/{self.session_id}/speaker-matches",
            {"speaker_cluster": "S1", "profile_id": profile},
        )
        self.assertEqual(assigned.status, 200)
        add_speaker_embedding(
            self.db, profile_id=profile, embedding=b"[0.1,0.2]", model="test", quality=.8,
            source_kind="microphone", segment_id=1, session_id=self.session_id,
            raw_speaker="chunk_1:SPEAKER_00", duration_seconds=1.2,
        )

        r = self.app.dispatch("DELETE", f"/api/v1/sessions/{self.session_id}/speaker-matches/S1")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["previous_profile_ids"], [profile])
        self.assertEqual(r.body["rejected_profile_ids"], [profile])
        self.assertEqual(r.body["updated_segments"], 2)
        self.assertFalse(r.body["already_unidentified"])

        transcript = self.app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/transcript?view=segments")
        self.assertTrue(all(x["speaker_profile_id"] is None for x in transcript.body["items"]))
        self.assertTrue(all(x["speaker_match_method"] == "user-unidentified" for x in transcript.body["items"]))
        speaker = self.app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/speakers").body["items"][0]
        self.assertEqual(speaker["rejected_profile_ids"], [profile])

        with connection(self.db) as con:
            self.assertIsNotNone(con.execute("SELECT id FROM speaker_profiles WHERE id=?", (profile,)).fetchone())
            eligible = con.execute("SELECT matching_eligible FROM speaker_embeddings WHERE segment_id=1").fetchone()[0]
        self.assertEqual(eligible, 0)

        again = self.app.dispatch("DELETE", f"/api/v1/sessions/{self.session_id}/speaker-matches/S1")
        self.assertEqual(again.status, 200)
        self.assertTrue(again.body["already_unidentified"])
        self.assertEqual(again.body["rejected_profile_ids"], [profile])

    def test_manual_rematch_overrides_previous_rejection(self):
        profile = create_speaker_profile(self.db, display_name="Alexandre", status="confirmed")
        self.app.dispatch(
            "POST", f"/api/v1/sessions/{self.session_id}/speaker-matches",
            {"speaker_cluster": "S1", "profile_id": profile},
        )
        add_speaker_embedding(
            self.db, profile_id=profile, embedding=b"[0.1,0.2]", model="test", quality=.8,
            source_kind="microphone", segment_id=1, session_id=self.session_id,
            raw_speaker="chunk_1:SPEAKER_00", duration_seconds=1.2,
        )
        self.app.dispatch("DELETE", f"/api/v1/sessions/{self.session_id}/speaker-matches/S1")
        r = self.app.dispatch(
            "POST", f"/api/v1/sessions/{self.session_id}/speaker-matches",
            {"speaker_cluster": "S1", "profile_id": profile},
        )
        self.assertEqual(r.status, 200)
        speaker = self.app.dispatch("GET", f"/api/v1/sessions/{self.session_id}/speakers").body["items"][0]
        self.assertEqual(speaker["rejected_profile_ids"], [])
        with connection(self.db) as con:
            self.assertEqual(con.execute("SELECT matching_eligible FROM speaker_embeddings WHERE segment_id=1").fetchone()[0], 1)

    def test_speaker_unidentify_unknown_cluster_has_stable_error(self):
        r = self.app.dispatch("DELETE", f"/api/v1/sessions/{self.session_id}/speaker-matches/S99")
        self.assertEqual(r.status, 404)
        self.assertEqual(r.body["error"]["code"], "speaker_cluster_not_found")

    def test_speaker_match_can_create_named_profile(self):
        r = self.app.dispatch("POST", f"/api/v1/sessions/{self.session_id}/speaker-matches", {"speaker_cluster": "S1", "profile_id": None, "display_name": "Marie"})
        self.assertEqual(r.status, 200)
        p = self.app.dispatch("GET", f"/api/v1/speakers/{r.body['speaker_profile_id']}")
        self.assertEqual(p.body["display_name"], "Marie")
        self.assertEqual(p.body["status"], "confirmed")

    def test_search(self):
        r = self.app.dispatch("GET", "/api/v1/search?q=Bonjour")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.body["items"])

    def test_errors_have_stable_code(self):
        r = self.app.dispatch("GET", "/api/v1/sessions/999999")
        self.assertEqual(r.status, 404)
        self.assertEqual(r.body["error"]["code"], "session_not_found")

    def test_openapi_documents_main_routes(self):
        spec = _openapi_spec()
        self.assertEqual(spec["openapi"], "3.1.0")
        self.assertEqual(spec["info"]["version"], API_VERSION)
        self.assertEqual(spec["servers"][0]["url"], "http://127.0.0.1:8766")
        for path in [
            "/api/v1/sessions",
            "/api/v1/sessions/{session_id}/transcript",
            "/api/v1/sessions/{session_id}/speaker-matches",
            "/api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}",
            "/api/v1/speakers",
            "/api/v1/events",
        ]:
            self.assertIn(path, spec["paths"])


if __name__ == "__main__":
    unittest.main()
