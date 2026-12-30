from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.api_performance import benchmark_api
from ambient_transcriber.batch import enqueue_all_closed_sessions, enqueue_session_batch
from ambient_transcriber.config import AppConfig
from ambient_transcriber.control import capture_state, set_live_transcription_preference, set_recording_enabled
from ambient_transcriber.session_structure import SessionStructureError, merge_sessions, merge_sessions_plan
from ambient_transcriber.storage import (
    claim_batch_transcription,
    close_session,
    connection,
    create_session,
    create_session_audio_archive,
    finalize_batch_cancel,
    get_batch_transcription,
    initialize_database,
    list_batch_transcriptions,
    now_iso,
    request_batch_cancel,
    update_session_audio_archive,
)


class V130Tests(unittest.TestCase):
    def setUp(self):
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

    def tearDown(self):
        self.tmp.cleanup()

    def _wav(self, name: str, seconds: float = 1.0) -> Path:
        path = self.root / name
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\0\0" * round(16000 * seconds))
        return path

    def _session(self, title: str, start: str, end: str) -> int:
        sid = create_session(self.db, origin="live_capture", started_at=start, title=title)
        with connection(self.db) as con:
            con.execute(
                """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (sid, 0, 800, "microphone", "mic", title, title, now_iso()),
            )
        close_session(self.db, sid, ended_at=end)
        wav = self._wav(f"s{sid}.wav")
        aid = create_session_audio_archive(
            self.db,
            session_id=sid,
            stream_id=None,
            source_kind="microphone",
            source_node="mic",
            audio_path=str(wav),
            started_at=start,
        )
        update_session_audio_archive(
            self.db,
            aid,
            ended_at=end,
            duration_ms=1000,
            size_bytes=wav.stat().st_size,
            state="retained",
        )
        with connection(self.db) as con:
            con.execute("UPDATE segments SET source_audio_archive_id=? WHERE session_id=?", (aid, sid))
        return sid

    def test_schema_v21_batch_cancel_columns(self):
        self.assertEqual(initialize_database(self.db)["schema_version"], 25)
        with connection(self.db) as con:
            cols = {r[1] for r in con.execute("PRAGMA table_info(batch_transcriptions)")}
            self.assertTrue({"run_now", "bypassed_guards_json", "cancel_requested_at", "cancelled_at"} <= cols)

    def test_auto_enqueue_does_not_reprocess_completed_session(self):
        sid = self._session("A", "2026-09-08T10:00:00+02:00", "2026-09-08T10:00:01+02:00")
        first = enqueue_session_batch(self.cfg, sid)
        with connection(self.db) as con:
            con.execute("UPDATE batch_transcriptions SET state='completed',completed_at=?,updated_at=? WHERE id=?", (now_iso(), now_iso(), first["id"]))
        self.cfg.batch.stt.local_whisper.model = "another-model"
        result = enqueue_all_closed_sessions(self.cfg)
        self.assertEqual(result["created_count"], 0)
        self.assertEqual(result["skipped"][0]["reason"], "already_completed")
        self.assertEqual(len(list_batch_transcriptions(self.db, session_id=sid)), 1)

    def test_run_now_marks_job_and_bypassed_guards(self):
        sid = self._session("A", "2026-09-08T10:00:00+02:00", "2026-09-08T10:00:01+02:00")
        item = enqueue_session_batch(self.cfg, sid, run_now=True)
        self.assertEqual(item["run_now"], 1)
        self.assertIn("schedule_window", item["bypassed_guards"])
        claimed = claim_batch_transcription(self.db, run_now_only=True)
        self.assertEqual(claimed["id"], item["id"])
        self.assertEqual(claimed["state"], "running")

    def test_pending_and_running_batch_can_be_cancelled(self):
        sid = self._session("A", "2026-09-08T10:00:00+02:00", "2026-09-08T10:00:01+02:00")
        pending = enqueue_session_batch(self.cfg, sid)
        cancelled = request_batch_cancel(self.db, str(pending["id"]))
        self.assertEqual(cancelled["state"], "cancelled")

        running = enqueue_session_batch(self.cfg, sid, force=True)
        claim_batch_transcription(self.db)
        cancelling = request_batch_cancel(self.db, str(running["id"]))
        self.assertEqual(cancelling["state"], "cancelling")
        done = finalize_batch_cancel(self.db, str(running["id"]))
        self.assertEqual(done["state"], "cancelled")

    def test_merge_pending_batches_cancelled_and_api_reenqueues_result(self):
        sid1 = self._session("A", "2026-09-08T10:00:00+02:00", "2026-09-08T10:00:01+02:00")
        sid2 = self._session("B", "2026-09-08T10:00:02+02:00", "2026-09-08T10:00:03+02:00")
        b1 = enqueue_session_batch(self.cfg, sid1)
        b2 = enqueue_session_batch(self.cfg, sid2)
        plan = merge_sessions_plan(self.db, [sid1, sid2], order=[sid1, sid2])
        self.assertTrue(plan["compatible"])
        self.assertEqual(len(plan["pending_batch_jobs_to_cancel"]), 2)

        response = ApiApplication(self.cfg).dispatch(
            "POST",
            "/api/v1/sessions/merge",
            {"session_ids": [sid1, sid2], "order": [sid1, sid2], "dry_run": False},
        )
        self.assertEqual(response.status, 201)
        result = response.body
        self.assertEqual(set(result["pending_batch_jobs_cancelled"]), {b1["id"], b2["id"]})
        self.assertIn("new_batch", result)
        self.assertEqual(get_batch_transcription(self.db, str(b1["id"]))["state"], "cancelled")
        self.assertEqual(get_batch_transcription(self.db, str(b2["id"]))["state"], "cancelled")
        merged_jobs = list_batch_transcriptions(self.db, session_id=int(result["result_session_id"]))
        self.assertEqual(len(merged_jobs), 1)
        self.assertEqual(merged_jobs[0]["state"], "pending")

    def test_merge_running_batch_is_still_blocking_with_details(self):
        sid1 = self._session("A", "2026-09-08T10:00:00+02:00", "2026-09-08T10:00:01+02:00")
        sid2 = self._session("B", "2026-09-08T10:00:02+02:00", "2026-09-08T10:00:03+02:00")
        enqueue_session_batch(self.cfg, sid1)
        claim_batch_transcription(self.db)
        with self.assertRaises(SessionStructureError) as ctx:
            merge_sessions_plan(self.db, [sid1, sid2], order=[sid1, sid2])
        self.assertEqual(ctx.exception.code, "session_structure_busy")
        self.assertEqual(ctx.exception.details["blockers"][0]["state"], "running")

    def test_record_and_live_transcription_are_independent_and_persistent(self):
        set_live_transcription_preference(self.cfg, False)
        set_recording_enabled(self.cfg, True)
        state = capture_state(self.cfg)
        self.assertTrue(state["recording_enabled"])
        self.assertFalse(state["live_transcription_preference"])
        self.assertFalse(state["live_transcription_active"])
        set_recording_enabled(self.cfg, False)
        set_recording_enabled(self.cfg, True)
        state2 = capture_state(self.cfg)
        self.assertFalse(state2["live_transcription_preference"])
        self.assertFalse(state2["live_transcription_active"])
        set_live_transcription_preference(self.cfg, True)
        self.assertTrue(capture_state(self.cfg)["live_transcription_active"])

    def test_api_121_capture_and_batch_controls(self):
        sid = self._session("A", "2026-09-08T10:00:00+02:00", "2026-09-08T10:00:01+02:00")
        app = ApiApplication(self.cfg)
        r = app.dispatch("PATCH", "/api/v1/capture/state", {"live_transcription_preference": False})
        self.assertEqual(r.status, 200)
        self.assertFalse(r.body["live_transcription_preference"])
        r = app.dispatch("POST", "/api/v1/batch/run-now", {"session_id": sid})
        self.assertEqual(r.status, 202)
        self.assertTrue(r.body["run_now"])
        bid = r.body["id"]
        r = app.dispatch("POST", f"/api/v1/batch-transcriptions/{bid}/cancel", {})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.body["state"], "cancelled")

    def test_api_benchmark_has_p50_p95_p99(self):
        result = benchmark_api(self.cfg, endpoints=["/api/v1/capture/state"], iterations=3, warmup=1)
        self.assertEqual(result["schema"], "ambient.api-benchmark.v1")
        latency = result["endpoints"][0]["latency_ms"]
        self.assertTrue({"p50", "p95", "p99"} <= set(latency))

    def test_cli_exposes_batch_and_capture_controls(self):
        from ambient_transcriber.cli import build_parser
        parser = build_parser()
        self.assertEqual(parser.parse_args(["batch-run-now", "--session", "42"]).session, 42)
        self.assertEqual(parser.parse_args(["batch-cancel", "--job", "abc"]).batch_id, "abc")
        self.assertEqual(parser.parse_args(["record", "start"]).state, "start")
        self.assertEqual(parser.parse_args(["live-transcription", "off"]).state, "off")


if __name__ == "__main__":
    unittest.main()
