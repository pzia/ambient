from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.config import AppConfig
from ambient_transcriber.session_structure import (
    SessionStructureError,
    get_session_structure_operation,
    merge_sessions,
    merge_sessions_plan,
    split_session,
    split_session_plan,
)
from ambient_transcriber.speaker_recognition import reindex_speaker_samples, reset_speaker_learning
from ambient_transcriber.storage import (
    add_speaker_embedding,
    close_session,
    connection,
    create_session,
    create_session_audio_archive,
    create_speaker_audio_sample,
    create_speaker_profile,
    get_session,
    initialize_database,
    list_session_audio_archives,
    list_speaker_profiles,
    now_iso,
    speaker_embedding_candidates,
    speaker_learning_generation,
    update_session_audio_archive,
)


class V129Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "db.sqlite3"
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.db
        initialize_database(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _wav(self, name: str, seconds: float = 3.0) -> Path:
        path = self.root / name
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\0\0" * round(16000 * seconds))
        return path

    def _session(self, title: str, start: str, end: str, texts: list[tuple[int, int, str, str, str]], *, audio: bool = True) -> tuple[int, list[int]]:
        sid = create_session(self.db, origin="live_capture", started_at=start, title=title)
        ids: list[int] = []
        with connection(self.db) as con:
            for a, b, text, raw, cluster in texts:
                cur = con.execute(
                    """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,created_at,session_speaker,speaker_cluster)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (sid, a, b, "microphone", "mic", text, text, now_iso(), raw, cluster),
                )
                ids.append(int(cur.lastrowid))
                con.execute("INSERT OR IGNORE INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)", (sid, cluster, now_iso()))
                cid = con.execute("SELECT id FROM session_speaker_clusters WHERE session_id=? AND label=?", (sid, cluster)).fetchone()[0]
                con.execute(
                    "INSERT OR REPLACE INTO session_speaker_members(session_id,raw_speaker,cluster_id,confidence,evidence_json,updated_at) VALUES (?,?,?,?,?,?)",
                    (sid, raw, cid, 1.0, "[]", now_iso()),
                )
        close_session(self.db, sid, ended_at=end)
        if audio:
            duration = max(x[1] for x in texts) / 1000.0
            wav = self._wav(f"s{sid}.wav", duration)
            aid = create_session_audio_archive(
                self.db, session_id=sid, stream_id=None, source_kind="microphone", source_node="mic", audio_path=str(wav), started_at=start
            )
            update_session_audio_archive(
                self.db, aid, ended_at=end, duration_ms=round(duration * 1000), size_bytes=wav.stat().st_size, state="retained"
            )
            with connection(self.db) as con:
                con.execute("UPDATE segments SET source_audio_archive_id=? WHERE session_id=?", (aid, sid))
        return sid, ids

    def test_schema_v20(self):
        self.assertEqual(initialize_database(self.db)["schema_version"], 25)
        with connection(self.db) as con:
            self.assertIsNotNone(con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='session_structure_operations'").fetchone())
            self.assertIsNotNone(con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='speaker_learning_resets'").fetchone())
            cols = {r[1] for r in con.execute("PRAGMA table_info(speaker_audio_samples)")}
            self.assertIn("learning_generation", cols)

    def test_split_is_non_destructive_and_clips_audio(self):
        sid, ids = self._session(
            "Réunion", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:03+02:00",
            [(0, 900, "gauche", "raw0", "S1"), (1200, 2200, "droite", "raw1", "S2")],
        )
        plan = split_session_plan(self.db, sid, before_segment_id=ids[1])
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["cut_at_ms"], 1200)
        done = split_session(self.db, sid, before_segment_id=ids[1], dry_run=False)
        self.assertEqual(len(done["result_session_ids"]), 2)
        source = get_session(self.db, sid)
        self.assertEqual(source["superseded_by_operation_id"], done["operation_id"])
        left, right = [get_session(self.db, x) for x in done["result_session_ids"]]
        self.assertEqual([s["final_text"] for s in left["segments"]], ["gauche"])
        self.assertEqual([s["final_text"] for s in right["segments"]], ["droite"])
        self.assertEqual(right["segments"][0]["started_at_ms"], 0)
        la = list_session_audio_archives(self.db, int(left["id"]))[0]
        ra = list_session_audio_archives(self.db, int(right["id"]))[0]
        self.assertEqual(int(la["duration_ms"]), 1200)
        self.assertEqual(int(ra["duration_ms"]), 1800)
        self.assertTrue(Path(la["audio_path"]).is_file())
        self.assertTrue(Path(ra["audio_path"]).is_file())
        op = get_session_structure_operation(self.db, done["operation_id"])
        self.assertEqual(op["source_session_ids"], [sid])
        self.assertEqual(op["result_session_ids"], done["result_session_ids"])

    def test_split_rejects_boundary_crossing_another_active_segment(self):
        sid, ids = self._session(
            "Overlap", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:03+02:00",
            [(0, 2000, "long", "raw0", "S1"), (1200, 1800, "boundary", "raw1", "S2")], audio=False,
        )
        with self.assertRaises(SessionStructureError) as ctx:
            split_session_plan(self.db, sid, before_segment_id=ids[1])
        self.assertEqual(ctx.exception.code, "invalid_session_split_point")

    def test_merge_preserves_timeline_and_never_equates_local_cluster_names(self):
        sid1, _ = self._session(
            "A", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:01+02:00",
            [(0, 900, "un", "SPEAKER_00", "S1")],
        )
        sid2, _ = self._session(
            "B", "2026-09-07T10:00:02+02:00", "2026-09-07T10:00:03+02:00",
            [(0, 900, "deux", "SPEAKER_00", "S1")],
        )
        plan = merge_sessions_plan(self.db, [sid1, sid2], order=[sid1, sid2])
        self.assertTrue(plan["compatible"])
        done = merge_sessions(self.db, [sid1, sid2], order=[sid1, sid2], dry_run=False)
        merged = get_session(self.db, done["result_session_id"])
        self.assertEqual([s["started_at_ms"] for s in merged["segments"]], [0, 2000])
        self.assertEqual({s["speaker_cluster"] for s in merged["segments"]}, {"S1", "S2"})
        self.assertEqual([s["structure_source_session_speaker"] for s in merged["segments"]], ["SPEAKER_00", "SPEAKER_00"])
        self.assertEqual([s["session_speaker"] for s in merged["segments"]], [f"{sid1}:SPEAKER_00", f"{sid2}:SPEAKER_00"])
        self.assertEqual(len(list_session_audio_archives(self.db, int(merged["id"]))), 2)

    def test_merge_overlap_is_reported_by_dry_run_and_rejected_on_execution(self):
        sid1, _ = self._session("A", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:02+02:00", [(0, 1000, "a", "x", "S1")], audio=False)
        sid2, _ = self._session("B", "2026-09-07T10:00:01+02:00", "2026-09-07T10:00:03+02:00", [(0, 1000, "b", "y", "S1")], audio=False)
        plan = merge_sessions_plan(self.db, [sid1, sid2], order=[sid1, sid2])
        self.assertFalse(plan["compatible"])
        self.assertIn("temporal_overlap", plan["incompatibilities"])
        with self.assertRaises(SessionStructureError) as ctx:
            merge_sessions(self.db, [sid1, sid2], order=[sid1, sid2], dry_run=False)
        self.assertEqual(ctx.exception.code, "sessions_not_mergeable")

    def test_acoustic_reset_preserves_identity_and_blocks_old_reindex(self):
        sid, ids = self._session("A", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:01+02:00", [(0, 900, "bonjour", "raw", "S1")], audio=False)
        pid = create_speaker_profile(self.db, display_name="Alice", status="confirmed")
        with connection(self.db) as con:
            con.execute("UPDATE segments SET speaker_profile_id=?,speaker_match_method='user-confirmed' WHERE id=?", (pid, ids[0]))
        add_speaker_embedding(
            self.db, profile_id=pid, embedding=b"x", model="model-x", quality=1.0, source_kind="microphone",
            segment_id=ids[0], session_id=sid, raw_speaker="raw", duration_seconds=1.0,
        )
        sample = self._wav("sample.wav", 1.0)
        create_speaker_audio_sample(
            self.db, session_id=sid, segment_id=ids[0], raw_speaker="raw", speaker_cluster="S1",
            audio_path=str(sample), duration_ms=1000, quality=1.0, source_kind="microphone",
        )
        dry = reset_speaker_learning(self.db, scope="acoustic", dry_run=True)
        self.assertEqual(dry["profiles_preserved"], 1)
        done = reset_speaker_learning(self.db, scope="acoustic", dry_run=False)
        self.assertEqual(done["generation_after"], 1)
        self.assertEqual(get_session(self.db, sid)["segments"][0]["speaker_profile_id"], pid)
        self.assertEqual(list_speaker_profiles(self.db)[0]["display_name"], "Alice")
        self.assertEqual(speaker_embedding_candidates(self.db, model="model-x"), [])
        reindex = reindex_speaker_samples(self.db, dry_run=True, model="wespeaker-resnet34")
        self.assertEqual(reindex["sample_count"], 0)
        self.assertEqual(speaker_learning_generation(self.db), 1)

    def test_full_reset_retires_profiles_without_deleting_transcript(self):
        sid, ids = self._session("A", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:01+02:00", [(0, 900, "texte conservé", "raw", "S1")], audio=False)
        pid = create_speaker_profile(self.db, display_name="Bob", status="confirmed")
        with connection(self.db) as con:
            con.execute("UPDATE segments SET speaker_profile_id=?,speaker_match_method='user-confirmed' WHERE id=?", (pid, ids[0]))
        result = reset_speaker_learning(self.db, scope="full", dry_run=False)
        self.assertEqual(result["profiles_removed"], 1)
        self.assertEqual(result["assignments_removed"], 1)
        segment = get_session(self.db, sid)["segments"][0]
        self.assertEqual(segment["final_text"], "texte conservé")
        self.assertIsNone(segment["speaker_profile_id"])
        self.assertEqual(list_speaker_profiles(self.db), [])
        with connection(self.db) as con:
            profile = con.execute("SELECT display_name,status,reset_at FROM speaker_profiles WHERE id=?", (pid,)).fetchone()
        self.assertIsNone(profile[0])
        self.assertEqual(profile[1], "reset")
        self.assertTrue(profile[2])

    def test_api_120_routes(self):
        sid, ids = self._session(
            "API", "2026-09-07T10:00:00+02:00", "2026-09-07T10:00:02+02:00",
            [(0, 900, "a", "raw0", "S1"), (1100, 1900, "b", "raw1", "S2")], audio=False,
        )
        app = ApiApplication(self.cfg)
        preview = app.dispatch("POST", f"/api/v1/sessions/{sid}/split", {"before_segment_id": ids[1], "dry_run": True})
        self.assertEqual(preview.status, 200)
        execute = app.dispatch("POST", f"/api/v1/sessions/{sid}/split", {"before_segment_id": ids[1], "dry_run": False})
        self.assertEqual(execute.status, 201)
        op = app.dispatch("GET", f"/api/v1/session-structure-operations/{execute.body['operation_id']}")
        self.assertEqual(op.status, 200)
        reset = app.dispatch("POST", "/api/v1/speaker-recognition/reset", {"scope": "acoustic", "dry_run": True})
        self.assertEqual(reset.status, 200)
        self.assertTrue(reset.body["dry_run"])

    def test_openapi_120_contains_ccr_038_039(self):
        spec = _openapi_spec()
        self.assertEqual(spec["info"]["version"], "1.29.0")
        self.assertIn("/api/v1/sessions/{session_id}/split", spec["paths"])
        self.assertIn("/api/v1/sessions/merge", spec["paths"])
        self.assertIn("/api/v1/session-structure-operations", spec["paths"])
        self.assertIn("/api/v1/speaker-recognition/reset", spec["paths"])
        self.assertIn("SpeakerRecognitionResetRequest", spec["components"]["schemas"])
        self.assertIn("SessionStructureOperation", spec["components"]["schemas"])


if __name__ == "__main__":
    unittest.main()
