from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.batch import batch_status, compare_batch_to_live, enqueue_session_batch, execute_batch_transcription
from ambient_transcriber.cli import API_SERVICE, SERVICE, main
from ambient_transcriber.config import AppConfig
from ambient_transcriber.reference_benchmark import _aggregate_reference_benchmarks
from ambient_transcriber.storage import (
    close_session, connection, create_session, create_session_audio_archive, get_session,
    initialize_database, promote_batch_transcription, update_session_audio_archive,
)


class _FakeBackend:
    def ready(self): return True
    def engine_name(self): return "local_whisper:faster-whisper:small"
    def transcribe(self, audio_path: Path, **kwargs):
        return {"text":"budget projet budget planning", "segments":[
            {"start":0.0,"end":2.0,"text":"budget projet budget planning", "words":[]}
        ]}


class V127Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.db=self.root/'db.sqlite3'; self.wav=self.root/'a.wav'
        with wave.open(str(self.wav),'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b'\0\0'*(16000*3))
        self.cfg=AppConfig(); self.cfg.storage.database_path=self.db; self.cfg.speaker.enabled=False
        initialize_database(self.db)
        self.sid=create_session(self.db,origin='live_capture',started_at='2026-09-07T08:00:00+02:00',title='Sans titre')
        aid=create_session_audio_archive(self.db,session_id=self.sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(self.wav),started_at='2026-09-07T08:00:00+02:00')
        update_session_audio_archive(self.db,aid,ended_at='2026-09-07T08:00:03+02:00',duration_ms=3000,size_bytes=self.wav.stat().st_size,state='retained')
        close_session(self.db,self.sid,ended_at='2026-09-07T08:00:03+02:00')

    def tearDown(self): self.tmp.cleanup()

    def _complete(self):
        job=enqueue_session_batch(self.cfg,self.sid)
        with patch('ambient_transcriber.batch.create_stt_backend',return_value=_FakeBackend()):
            execute_batch_transcription(self.cfg,job['id'])
        return job['id']

    def test_batch_autotitles_only_untitled_session(self):
        self._complete()
        self.assertNotEqual(get_session(self.db,self.sid)['title'],'Sans titre')
        with connection(self.db) as con: con.execute("UPDATE sessions SET title='Titre manuel' WHERE id=?",(self.sid,))
        job=enqueue_session_batch(self.cfg,self.sid,force=True)
        with patch('ambient_transcriber.batch.create_stt_backend',return_value=_FakeBackend()): execute_batch_transcription(self.cfg,job['id'])
        self.assertEqual(get_session(self.db,self.sid)['title'],'Titre manuel')

    def test_pending_batch_can_be_deleted_via_api(self):
        job=enqueue_session_batch(self.cfg,self.sid)
        r=ApiApplication(self.cfg).dispatch('DELETE',f"/api/v1/batch-transcriptions/{job['id']}")
        self.assertEqual(r.status,200); self.assertTrue(r.body['deleted'])

    def test_compare_and_promote_batch_explicitly(self):
        with connection(self.db) as con:
            con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,raw_text,final_text,created_at) VALUES (?,?,?,?,?,?,?)",
                        (self.sid,0,1500,'microphone','ancien texte','ancien texte','2026-09-07T08:00:01+02:00'))
        batch_id=self._complete()
        cmp=compare_batch_to_live(self.db,batch_id)
        self.assertGreater(cmp['change_count'],0); self.assertTrue(cmp['can_promote'])
        plan=promote_batch_transcription(self.db,batch_id,dry_run=True)
        self.assertEqual(plan['superseded_segment_count'],1); self.assertEqual(plan['new_segment_count'],1)
        done=promote_batch_transcription(self.db,batch_id)
        self.assertTrue(done['promoted'])
        with connection(self.db) as con:
            visible=con.execute("SELECT final_text FROM segments WHERE session_id=? AND COALESCE(is_superseded,0)=0",(self.sid,)).fetchall()
            old=con.execute("SELECT count(*) FROM segments WHERE session_id=? AND COALESCE(is_superseded,0)=1",(self.sid,)).fetchone()[0]
        self.assertEqual([r[0] for r in visible],['budget projet budget planning']); self.assertEqual(old,1)

    def test_batch_status_exposes_loaded_config_diagnostics(self):
        cfgfile=self.root/'config.toml'; cfgfile.write_text('[batch]\nenabled=true\n',encoding='utf-8')
        self.cfg.loaded_config_path=cfgfile; self.cfg.loaded_config_at='2026-09-07T08:00:00+02:00'; self.cfg.loaded_config_mtime_ns=cfgfile.stat().st_mtime_ns
        status=batch_status(self.cfg)
        self.assertEqual(status['config_source']['path'],str(cfgfile)); self.assertFalse(status['config_source']['stale'])
        cfgfile.write_text('[batch]\nenabled=false\n',encoding='utf-8')
        self.assertTrue(batch_status(self.cfg)['config_source']['stale'])

    def test_generic_restart_controls_daemon_and_api(self):
        calls=[]
        with patch('ambient_transcriber.cli._systemctl',side_effect=lambda *a,**k: calls.append(a)):
            self.assertEqual(main(['restart']),0)
        self.assertEqual(calls,[('restart',SERVICE,API_SERVICE)])

    def test_reference_benchmark_aggregate_uses_medians(self):
        samples=[
            {'stt':{'results':[{'id':'x','state':'completed','wer':.2,'cer':.1,'rtf':.5,'latency_ms':1000}]},'diarization':{'state':'completed','metrics':{'der_approx':.3}}},
            {'stt':{'results':[{'id':'x','state':'completed','wer':.4,'cer':.3,'rtf':.7,'latency_ms':2000}]},'diarization':{'state':'completed','metrics':{'der_approx':.1}}},
        ]
        agg=_aggregate_reference_benchmarks(samples)
        self.assertAlmostEqual(agg['stt'][0]['wer_median'],.3); self.assertAlmostEqual(agg['diarization']['der_approx_median'],.2)

    def test_openapi_118_batch_ui_compare_promote(self):
        from ambient_transcriber.api import _openapi_spec
        spec=_openapi_spec()
        self.assertEqual(spec["info"]["version"],"1.29.0")
        self.assertIn("delete",spec["paths"]["/api/v1/batch-transcriptions/{batch_id}"])
        self.assertIn("/api/v1/batch-transcriptions/{batch_id}/comparison",spec["paths"])
        self.assertIn("/api/v1/batch-transcriptions/{batch_id}/promote",spec["paths"])
        self.assertIn("config_source",spec["components"]["schemas"]["BatchStatus"]["properties"])
        self.assertIn("display_name",spec["components"]["schemas"]["BatchTranscription"]["properties"])


if __name__=='__main__': unittest.main()
