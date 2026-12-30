from __future__ import annotations

import io
import tempfile
import unittest
import urllib.error
import threading
import time
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.daemon import DaemonState, ProcessingWorker
from ambient_transcriber.config import AppConfig
from ambient_transcriber.providers import ProviderError, ProviderManager, _request_json
from ambient_transcriber.storage import (
    add_speaker_embedding,
    clear_provider_block,
    close_session,
    connection,
    create_session,
    enqueue_audio_job,
    get_provider_block,
    get_speaker_profile,
    get_stt_mode,
    global_metrics,
    initialize_database,
    list_speaker_operations,
    merge_speaker_profiles,
    prune_ghost_sessions,
    set_stt_mode,
    split_speaker_profile,
    undo_speaker_operation,
)
from ambient_transcriber.util import now_iso


class V110Tests(unittest.TestCase):
    def cfg(self, td: str) -> AppConfig:
        cfg = AppConfig()
        cfg.storage.database_path = Path(td) / "ambient.sqlite3"
        cfg.audio.temp_root = Path(td) / "runtime"
        cfg.providers["main"].base_url = "https://provider.invalid"
        return cfg

    def test_schema_v9_and_record_only_protects_backlog(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self.cfg(td)
            self.assertEqual(initialize_database(cfg.storage.database_path)["schema_version"], 25)
            sid = create_session(cfg.storage.database_path, origin="live_capture", started_at=now_iso())
            jid = enqueue_audio_job(cfg.storage.database_path, session_id=sid, payload={"audio_path": str(Path(td)/"x.wav")}, expires_at="2026-08-26T10:00:00+02:00")
            set_stt_mode(cfg.storage.database_path, "record-only")
            self.assertEqual(get_stt_mode(cfg.storage.database_path), "record-only")
            with connection(cfg.storage.database_path) as con:
                row = con.execute("SELECT expires_at,state FROM processing_jobs WHERE id=?", (jid,)).fetchone()
                self.assertIsNone(row[0])
                self.assertEqual(row[1], "pending")
            set_stt_mode(cfg.storage.database_path, "active")
            self.assertEqual(get_stt_mode(cfg.storage.database_path), "active")

    def test_hard_daily_quota_is_persistent_and_clearable(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self.cfg(td)
            initialize_database(cfg.storage.database_path)
            manager = ProviderManager(cfg, "main")
            manager._open(ProviderError('Provider HTTP 429: {"detail":"1000 requests per day exceeded (remaining: 0)."}', kind="quota_exhausted", status_code=429))
            block = get_provider_block(cfg.storage.database_path, "main")
            self.assertIsNotNone(block)
            self.assertEqual(block["kind"], "quota_exhausted")
            self.assertEqual(manager.snapshot()["state"], "quota_exhausted")
            self.assertTrue(clear_provider_block(cfg.storage.database_path, "main"))
            self.assertIsNone(get_provider_block(cfg.storage.database_path, "main"))

    def test_http_429_daily_body_classified_as_hard_quota(self):
        error = urllib.error.HTTPError(
            "https://x", 429, "Too Many Requests", {}, io.BytesIO(b'{"detail":"1000 requests per day exceeded (remaining: 0)."}')
        )
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ProviderError) as ctx:
                _request_json("https://x", api_key="x")
        self.assertEqual(ctx.exception.kind, "quota_exhausted")

    def _speaker_fixture(self, cfg: AppConfig):
        initialize_database(cfg.storage.database_path)
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at=now_iso())
        with connection(cfg.storage.database_path) as con:
            a = int(con.execute("INSERT INTO speaker_profiles(display_name,status,consent_status,created_at,updated_at) VALUES ('Alice','confirmed','unset',?,?)", (now_iso(),now_iso())).lastrowid)
            b = int(con.execute("INSERT INTO speaker_profiles(display_name,status,consent_status,created_at,updated_at) VALUES ('Bob','confirmed','unset',?,?)", (now_iso(),now_iso())).lastrowid)
            con.execute("INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)", (sid,"S1",now_iso()))
            seg = int(con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,raw_text,speaker_cluster,speaker_profile_id) VALUES (?,?,?,?,?,?,?)", (sid,0,1000,"microphone","bonjour","S1",a)).lastrowid)
        add_speaker_embedding(cfg.storage.database_path, profile_id=a, embedding=b"1234", model="m", quality=1.0, source_kind="microphone", segment_id=seg, session_id=sid, raw_speaker="raw", duration_seconds=1.0)
        return sid,a,b,seg

    def test_speaker_merge_audit_and_undo(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid,a,b,seg=self._speaker_fixture(cfg)
            result=merge_speaker_profiles(cfg.storage.database_path,a,b)
            self.assertTrue(result["undo_available"])
            self.assertEqual(get_speaker_profile(cfg.storage.database_path,a)["status"],"merged")
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT speaker_profile_id FROM segments WHERE id=?",(seg,)).fetchone()[0],b)
            ops=list_speaker_operations(cfg.storage.database_path,profile_id=a)
            self.assertEqual(ops[0]["operation_type"],"merge")
            undone=undo_speaker_operation(cfg.storage.database_path,result["operation_id"])
            self.assertFalse(undone["already_undone"])
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT speaker_profile_id FROM segments WHERE id=?",(seg,)).fetchone()[0],a)
            self.assertEqual(get_speaker_profile(cfg.storage.database_path,a)["status"],"confirmed")

    def test_speaker_split_and_undo(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid,a,b,seg=self._speaker_fixture(cfg)
            result=split_speaker_profile(cfg.storage.database_path,a,sid,"S1",display_name="Alice bureau")
            new_id=result["new_profile_id"]
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT speaker_profile_id FROM segments WHERE id=?",(seg,)).fetchone()[0],new_id)
            undo_speaker_operation(cfg.storage.database_path,result["operation_id"])
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT speaker_profile_id FROM segments WHERE id=?",(seg,)).fetchone()[0],a)
                self.assertIsNone(con.execute("SELECT id FROM speaker_profiles WHERE id=?",(new_id,)).fetchone())

    def test_ghost_session_pruning_preserves_backlog(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); initialize_database(cfg.storage.database_path)
            ghost=create_session(cfg.storage.database_path,origin="live_capture",started_at=now_iso()); close_session(cfg.storage.database_path,ghost)
            keep=create_session(cfg.storage.database_path,origin="live_capture",started_at=now_iso()); close_session(cfg.storage.database_path,keep)
            enqueue_audio_job(cfg.storage.database_path,session_id=keep,payload={"audio_path":"/tmp/keep.wav"},expires_at=None)
            self.assertEqual(prune_ghost_sessions(cfg.storage.database_path),1)
            with connection(cfg.storage.database_path) as con:
                self.assertIsNone(con.execute("SELECT id FROM sessions WHERE id=?",(ghost,)).fetchone())
                self.assertIsNotNone(con.execute("SELECT id FROM sessions WHERE id=?",(keep,)).fetchone())

    def test_metrics_and_api_stt_controls(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); initialize_database(cfg.storage.database_path)
            metrics=global_metrics(cfg.storage.database_path,temp_root=cfg.audio.temp_root,hours=2)
            self.assertEqual(metrics["window_hours"],2)
            app=ApiApplication(cfg)
            self.assertEqual(app.dispatch("POST","/api/v1/stt/pause").body["stt_mode"],"record-only")
            self.assertEqual(app.dispatch("GET","/api/v1/stt/status").body["stt_mode"],"record-only")
            self.assertEqual(app.dispatch("POST","/api/v1/stt/resume",{}).body["stt_mode"],"active")
            self.assertEqual(app.dispatch("GET","/api/v1/metrics").status,200)


    def test_processing_worker_makes_zero_provider_calls_in_record_only(self):
        class FakeProvider:
            def __init__(self): self.ready_calls=0; self.transcribe_calls=0
            def ready(self): self.ready_calls += 1; return True
            def transcribe(self, *a, **kw): self.transcribe_calls += 1; return {"segments": []}
            def snapshot(self): return {"state":"closed"}
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); initialize_database(cfg.storage.database_path)
            sid=create_session(cfg.storage.database_path,origin="live_capture",started_at=now_iso())
            enqueue_audio_job(cfg.storage.database_path,session_id=sid,payload={"audio_path":str(Path(td)/"missing.wav")},expires_at=None)
            set_stt_mode(cfg.storage.database_path,"record-only")
            fake=FakeProvider(); stop=threading.Event(); worker=ProcessingWorker(cfg,stop,DaemonState(),fake)
            worker.start(); time.sleep(0.65); stop.set(); worker.join(2)
            self.assertEqual(fake.ready_calls,0); self.assertEqual(fake.transcribe_calls,0)
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT state FROM processing_jobs").fetchone()[0],"pending")

    def test_api_speaker_merge_split_audit_undo(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid,a,b,seg=self._speaker_fixture(cfg); app=ApiApplication(cfg)
            r=app.dispatch("POST",f"/api/v1/speakers/{a}/merge",{"target_profile_id":b})
            self.assertEqual(r.status,200); op=r.body["operation_id"]
            self.assertEqual(app.dispatch("GET",f"/api/v1/speaker-operations?profile_id={a}").body["items"][0]["id"],op)
            self.assertEqual(app.dispatch("POST",f"/api/v1/speaker-operations/{op}/undo",{}).status,200)
            r=app.dispatch("POST",f"/api/v1/speakers/{a}/split",{"session_id":sid,"speaker_cluster":"S1","display_name":"A2"})
            self.assertEqual(r.status,200)


if __name__ == "__main__":
    unittest.main()
