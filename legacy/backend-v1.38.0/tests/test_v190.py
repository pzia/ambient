from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig
from ambient_transcriber.daemon import FixedCaptureWorker, DaemonState, cleanup_spool
from ambient_transcriber.refinement import refine_session
from ambient_transcriber.storage import (
    create_session, create_speaker_audio_sample, enqueue_audio_job, initialize_database,
    queue_stats, session_speaker_audio_samples, connection,
)
from ambient_transcriber.streams import CaptureTarget


class V190RefinementTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_budget_exhaustion_returns_partial_reusable_result(self, get_session, provider_client, set_text):
        cfg=AppConfig(); cfg.refinement.model="text-model"; cfg.refinement.max_provider_calls_per_run=2
        get_session.return_value={"segments":[
            {"id":i,"raw_text":f"texte {i}","final_text":f"texte {i}","speaker_cluster":"S1","is_duplicate":0}
            for i in range(1,5)
        ]}
        client=mock.Mock()
        def answer(**kwargs):
            rows=json.loads(kwargs["messages"][1]["content"])["segments"]
            if len(rows)>2:
                return {"choices":[{"finish_reason":"length","message":{"content":""}}]}
            return {"choices":[{"finish_reason":"stop","message":{"content":json.dumps({"segments":[{"id":r["id"],"text":r["text"]+"."} for r in rows]})}}]}
        client.chat_completion.side_effect=answer; provider_client.return_value=client
        result=refine_session(cfg,19)
        self.assertFalse(result["complete"]); self.assertTrue(result["budget_exhausted"])
        self.assertEqual(result["updated"],2); self.assertEqual(result["remaining"],2)
        self.assertEqual(result["provider_calls"],2); self.assertEqual(set_text.call_count,2)


class V190SpoolTests(unittest.TestCase):
    def test_cleanup_never_deletes_wav_owned_by_pending_job(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=AppConfig(); cfg.storage.database_path=Path(td)/"data/db.sqlite3"; cfg.audio.temp_root=Path(td)/"runtime"; cfg.audio.max_temp_age_minutes=1
            initialize_database(cfg.storage.database_path)
            sid=create_session(cfg.storage.database_path, origin="live_capture", started_at=datetime.now(timezone.utc).isoformat())
            spool=cfg.audio.temp_root/"spool"; spool.mkdir(parents=True)
            owned=spool/"owned.wav"; orphan=spool/"orphan.wav"; owned.write_bytes(b"x"); orphan.write_bytes(b"x")
            old=time.time()-3600; os.utime(owned,(old,old)); os.utime(orphan,(old,old))
            expires=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
            enqueue_audio_job(cfg.storage.database_path,session_id=sid,payload={"audio_path":str(owned)},expires_at=expires)
            cleanup_spool(cfg)
            self.assertTrue(owned.exists()); self.assertFalse(orphan.exists())


class V190CaptureWatchdogTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.daemon.select.select", return_value=([],[],[]))
    def test_live_process_without_pcm_is_marked_stalled(self, _select):
        cfg=AppConfig(); cfg.audio.capture_stall_seconds=0.01
        target=CaptureTarget(key="input:test", capture_source="test", endpoint_name="test", kind="microphone", direction="input", device_key="d", device_label="d", default=False, reasons=(), client_stream_ids=(), applications=(), properties={})
        w=FixedCaptureWorker(cfg,target,1,mock.Mock(is_set=lambda:False),DaemonState(),lambda *x:None)
        proc=mock.Mock(); proc.poll.return_value=None; proc.stdout.fileno.return_value=42; proc.pid=123
        w.process=proc; w.last_pcm_monotonic=time.monotonic()-1
        data=w._read_exact(w.frame_bytes)
        self.assertEqual(data,b""); self.assertTrue(w.stalled)


class V190PreviewStorageTests(unittest.TestCase):
    def test_samples_are_ranked_and_internal_path_not_needed_by_ui(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"db.sqlite3"; initialize_database(db)
            sid=create_session(db,origin="live_capture",started_at=datetime.now(timezone.utc).isoformat())
            # Minimal segment satisfying FK.
            with connection(db) as con:
                cur=con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,session_speaker,speaker_cluster,raw_text) VALUES (?,?,?,?,?,?,?)",(sid,0,1000,"microphone","chunk_1:SPEAKER_00","S1","x")); seg=int(cur.lastrowid)
            create_speaker_audio_sample(db,session_id=sid,segment_id=seg,raw_speaker="chunk_1:SPEAKER_00",speaker_cluster="S1",audio_path=str(Path(td)/"a.wav"),duration_ms=5000,quality=.8,source_kind="microphone",keep_per_cluster=3)
            rows=session_speaker_audio_samples(db,sid,"S1")
            self.assertEqual(len(rows),1); self.assertEqual(rows[0]["duration_ms"],5000)

    @mock.patch("ambient_transcriber.api.time.sleep")
    @mock.patch("ambient_transcriber.api.get_capture_exclusion_lease")
    @mock.patch("ambient_transcriber.api.create_capture_exclusion_lease")
    @mock.patch("ambient_transcriber.api.get_speaker_audio_sample")
    @mock.patch("ambient_transcriber.api.session_detail")
    def test_preview_contract_waits_for_active_ack(self, session_detail, get_sample, create_lease, get_lease, _sleep):
        with tempfile.TemporaryDirectory() as td:
            wav=Path(td)/"s.wav"; wav.write_bytes(b"RIFF")
            cfg=AppConfig(); cfg.storage.database_path=Path(td)/"db.sqlite3"; initialize_database(cfg.storage.database_path)
            session_detail.return_value={"id":15}; get_sample.return_value={"id":7,"session_id":15,"audio_path":str(wav)}
            get_lease.return_value={"id":"x","state":"active"}
            r=ApiApplication(cfg).dispatch("POST","/api/v1/sessions/15/speaker-samples/7/preview")
            self.assertEqual(r.status,201); self.assertTrue(r.body["audio_url"].startswith("/api/v1/audio-previews/")); create_lease.assert_called_once()


if __name__ == "__main__":
    unittest.main()

class V190PreviewLeaseTests(unittest.TestCase):
    def test_release_is_strictly_idempotent(self):
        from ambient_transcriber.storage import create_capture_exclusion_lease, activate_capture_exclusion_lease, request_release_capture_exclusion
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"db.sqlite3"; initialize_database(db)
            sid=create_session(db,origin="live_capture",started_at=datetime.now(timezone.utc).isoformat())
            with connection(db) as con:
                cur=con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,raw_text) VALUES (?,?,?,?,?)",(sid,0,1000,"microphone","x")); seg=int(cur.lastrowid)
            sample,_=create_speaker_audio_sample(db,session_id=sid,segment_id=seg,raw_speaker=None,speaker_cluster="S1",audio_path=str(Path(td)/"a.wav"),duration_ms=1000,quality=.8,source_kind="microphone")
            exp=(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()
            create_capture_exclusion_lease(db,lease_id="p",session_id=sid,sample_id=sample,pre_margin_ms=0,post_margin_ms=800,expires_at=exp)
            activate_capture_exclusion_lease(db,"p")
            first=request_release_capture_exclusion(db,"p"); second=request_release_capture_exclusion(db,"p")
            self.assertEqual(first["release_after"],second["release_after"])

class V190ResetTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.reset_data.subprocess.run")
    @mock.patch("ambient_transcriber.reset_data._active", return_value=False)
    def test_reset_data_removes_db_runtime_samples_but_not_ui_or_config(self, _active, _run):
        from ambient_transcriber.reset_data import reset_data
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); cfg=AppConfig(); cfg.storage.database_path=root/"data/transcriber.sqlite3"; cfg.audio.temp_root=root/"runtime"
            initialize_database(cfg.storage.database_path)
            sid=create_session(cfg.storage.database_path,origin="live_capture",started_at=datetime.now(timezone.utc).isoformat())
            samples=cfg.storage.database_path.parent/"speaker-samples"; samples.mkdir(); (samples/"x.wav").write_bytes(b"x")
            cfg.audio.temp_root.mkdir(); (cfg.audio.temp_root/"spool").mkdir(); (cfg.audio.temp_root/"spool/x.wav").write_bytes(b"x")
            ui=root/"ui"; ui.mkdir(); (ui/"index.html").write_text("ok")
            result=reset_data(cfg)
            self.assertTrue(result["ok"]); self.assertTrue(cfg.storage.database_path.exists())
            self.assertFalse(samples.exists()); self.assertFalse((cfg.audio.temp_root/"spool").exists()); self.assertTrue((ui/"index.html").exists())
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM sessions").fetchone()[0],0)

class V190MissingAudioTests(unittest.TestCase):
    def test_missing_audio_is_terminal_not_retried(self):
        from ambient_transcriber.storage import claim_job, fail_job_missing_audio
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"db.sqlite3"; initialize_database(db)
            sid=create_session(db,origin="live_capture",started_at=datetime.now(timezone.utc).isoformat())
            jid=enqueue_audio_job(db,session_id=sid,payload={"audio_path":str(Path(td)/"missing.wav")})
            job=claim_job(db); self.assertEqual(job["id"],jid)
            fail_job_missing_audio(db,jid,str(Path(td)/"missing.wav"))
            self.assertEqual(queue_stats(db).get("failed"),1); self.assertIsNone(claim_job(db))

class V190GateOrderingTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.daemon.maintain_capture_exclusion_leases", return_value=True)
    @mock.patch("ambient_transcriber.daemon.activate_capture_exclusion_lease")
    @mock.patch("ambient_transcriber.daemon.requested_capture_exclusion_leases", return_value=[{"id":"lease-1"}])
    def test_gate_and_buffer_discard_happen_before_ack(self, _requested, activate, _maintain):
        from ambient_transcriber.daemon import sync_capture_exclusion_gate
        cfg=AppConfig(); gate=__import__('threading').Event(); buffers=mock.Mock(); buffers.discard_all.return_value=2; state=DaemonState()
        def assertion(_db, _id):
            self.assertTrue(gate.is_set()); buffers.discard_all.assert_called_once()
        activate.side_effect=assertion
        self.assertTrue(sync_capture_exclusion_gate(cfg,gate,buffers,state)); activate.assert_called_once()
