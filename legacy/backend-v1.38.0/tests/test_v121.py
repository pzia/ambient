from __future__ import annotations

import tempfile
import wave
from pathlib import Path
from unittest import mock
import unittest

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig
from ambient_transcriber.daemon import DaemonState, SessionCoordinator
from ambient_transcriber.reprocessing import request_audio_reprocess, execute_audio_reprocess
from ambient_transcriber.retention import session_audio_status, enforce_retention_policy
from ambient_transcriber.storage import (
    connection, initialize_database, create_session, close_session,
    create_session_audio_archive, update_session_audio_archive,
    request_audio_reprocess_cancel, get_audio_reprocess_job,
    mark_audio_reprocess_running, create_continue_session_command,
    release_session_retention_lease, active_session_retention_protections,
)


def cfg(root: Path) -> AppConfig:
    c=AppConfig(); c.storage.database_path=root/'db.sqlite3'; c.storage.retained_audio_path=root/'retained'; c.audio.temp_root=root/'runtime'; return c


def wav(path: Path, seconds: float=1.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path),'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b'\0\0'*int(16000*seconds))


class FakeBackend:
    def __init__(self, on_transcribe=None): self.on_transcribe=on_transcribe
    def transcribe(self, audio_path, *, model, language, response_format):
        if self.on_transcribe: self.on_transcribe()
        return {'text':'bonjour','segments':[{'start':0,'end':.8,'text':'bonjour'}]}


class FakeDiarizer:
    def ready(self): return True
    def diarize(self, path): return [{'start':0,'end':1,'speaker':'S01'}]


class V121Tests(unittest.TestCase):
    def test_pending_reprocess_cancel_is_immediate_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); c=cfg(root); initialize_database(c.storage.database_path)
            sid=create_session(c.storage.database_path,origin='live_capture',started_at='2026-09-03T10:00:00+00:00')
            f=root/'a.wav'; wav(f)
            aid=create_session_audio_archive(c.storage.database_path,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(f),started_at='2026-09-03T10:00:00+00:00')
            update_session_audio_archive(c.storage.database_path,aid,ended_at='2026-09-03T10:00:01+00:00',duration_ms=1000,size_bytes=f.stat().st_size,state='retained')
            job=request_audio_reprocess(c,sid,{'processing':'stt','strategy':'append'})
            out=request_audio_reprocess_cancel(c.storage.database_path,job['id'])
            self.assertEqual(out['state'],'cancelled'); self.assertIsNotNone(out['cancel_requested_at']); self.assertIsNotNone(out['cancelled_at'])
            self.assertIn('job_cancelled_by_user',out['result']['warnings'])
            self.assertEqual(out['result']['job_id'],job['id'])
            self.assertEqual(out['result']['session_id'],sid)
            self.assertEqual(out['result']['processing'],'stt')
            self.assertEqual(out['result']['strategy'],'append')
            self.assertEqual(out['result']['archive_ids'],[aid])
            self.assertEqual(out['result']['provenance']['source'],'retained-session-audio')
            again=request_audio_reprocess_cancel(c.storage.database_path,job['id']); self.assertEqual(again['state'],'cancelled')
            with connection(c.storage.database_path) as con:
                self.assertEqual(con.execute('SELECT state FROM processing_jobs WHERE id=?',(job['processing_job_id'],)).fetchone()[0],'cancelled')
            api=ApiApplication(c).dispatch('POST',f"/api/v1/audio-reprocess-jobs/{job['id']}/cancel")
            self.assertEqual(api.status,200)

    def test_running_reprocess_cancel_waits_for_safe_point_and_writes_nothing_partial(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); c=cfg(root); db=c.storage.database_path; initialize_database(db)
            sid=create_session(db,origin='live_capture',started_at='2026-09-03T10:00:00+00:00')
            f=root/'a.wav'; wav(f)
            aid=create_session_audio_archive(db,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(f),started_at='2026-09-03T10:00:00+00:00')
            update_session_audio_archive(db,aid,ended_at='2026-09-03T10:00:01+00:00',duration_ms=1000,size_bytes=f.stat().st_size,state='retained')
            with connection(db) as con:
                con.execute("""INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,revision,created_at)
                               VALUES (?,?,?,?,?,?,?,?,?)""",(sid,0,900,'microphone','mic','source','source',1,'2026-09-03T10:00:00+00:00'))
                source_id=int(con.execute('SELECT last_insert_rowid()').fetchone()[0])
            job=request_audio_reprocess(c,sid,{'processing':'stt','strategy':'replace'})
            with connection(db) as con:
                con.execute("UPDATE processing_jobs SET state='running' WHERE id=?",(job['processing_job_id'],))
            mark_audio_reprocess_running(db,job['id'])
            backend=FakeBackend(lambda: request_audio_reprocess_cancel(db,job['id']))
            result=execute_audio_reprocess(c,backend,FakeDiarizer(),job['id'],engine_name='fake')
            final=get_audio_reprocess_job(db,job['id'])
            self.assertEqual(final['state'],'cancelled'); self.assertEqual(result['created_segment_ids'],[])
            with connection(db) as con:
                self.assertEqual(con.execute('SELECT count(*) FROM segments WHERE reprocess_job_id=?',(job['id'],)).fetchone()[0],0)
                self.assertEqual(con.execute('SELECT is_superseded FROM segments WHERE id=?',(source_id,)).fetchone()[0],0)

    def test_continue_closed_session_preserves_identity_timeline_and_replaces_atomically(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); c=cfg(root); db=c.storage.database_path; initialize_database(db)
            old=create_session(db,origin='live_capture',started_at='2026-09-03T08:00:00+00:00',title='Réunion')
            close_session(db,old,ended_at='2026-09-03T09:00:00+00:00')
            f=root/'old.wav'; wav(f)
            aid=create_session_audio_archive(db,session_id=old,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(f),started_at='2026-09-03T08:00:00+00:00')
            update_session_audio_archive(db,aid,ended_at='2026-09-03T09:00:00+00:00',duration_ms=3600000,size_bytes=f.stat().st_size,state='retained')
            active=create_session(db,origin='live_capture',started_at='2026-09-03T13:00:00+00:00',title='Current')
            state=DaemonState(); coord=SessionCoordinator(c,state); coord.session_id=active; state.set('current_session_id',active)
            result=coord.explicit_continue(session_id=old,replace_active=True,continued_at=__import__('datetime').datetime.fromisoformat('2026-09-03T13:15:00+00:00'))
            self.assertEqual(result['id'],old); self.assertEqual(result['started_at'],'2026-09-03T08:00:00+00:00'); self.assertEqual(result['previous_ended_at'],'2026-09-03T09:00:00+00:00')
            with connection(db) as con:
                t=con.execute('SELECT status,ended_at,started_at FROM sessions WHERE id=?',(old,)).fetchone(); a=con.execute('SELECT status FROM sessions WHERE id=?',(active,)).fetchone()
            self.assertEqual(t['status'],'open'); self.assertIsNone(t['ended_at']); self.assertEqual(a['status'],'closed'); self.assertEqual(coord.session_id,old)

    def test_continue_lease_is_observable_and_blocks_rolling_purge(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); c=cfg(root); db=c.storage.database_path; initialize_database(db)
            c.audio.session_retention.mode='rolling'; c.audio.session_retention.keep_sessions=0; c.audio.session_retention.max_age_days=0; c.audio.session_retention.max_disk_mb=1
            sid=create_session(db,origin='live_capture',started_at='2026-09-01T08:00:00+00:00'); close_session(db,sid,ended_at='2026-09-01T09:00:00+00:00')
            f=root/'retained'/'old.wav'; wav(f)
            aid=create_session_audio_archive(db,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(f),started_at='2026-09-01T08:00:00+00:00')
            update_session_audio_archive(db,aid,ended_at='2026-09-01T09:00:00+00:00',duration_ms=3600000,size_bytes=f.stat().st_size,state='retained')
            create_continue_session_command(db,command_id='cmd',session_id=sid,replace_active=False,retention_lease_id='lease',lease_seconds=30)
            status=session_audio_status(c,sid); self.assertTrue(status['retention_protected']); self.assertIn('continue-transition',status['retention_protection_reasons'])
            enforce_retention_policy(c); self.assertTrue(f.exists())
            release_session_retention_lease(db,'lease'); self.assertFalse(active_session_retention_protections(db,sid))

    def test_continue_api_uses_same_session_id(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); c=cfg(root); db=c.storage.database_path; initialize_database(db)
            sid=create_session(db,origin='live_capture',started_at='2026-09-03T08:00:00+00:00'); close_session(db,sid,ended_at='2026-09-03T09:00:00+00:00')
            f=root/'a.wav'; wav(f); aid=create_session_audio_archive(db,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(f),started_at='2026-09-03T08:00:00+00:00'); update_session_audio_archive(db,aid,ended_at='2026-09-03T09:00:00+00:00',duration_ms=1000,size_bytes=f.stat().st_size,state='retained')
            completed={'state':'completed','result':{'id':sid,'status':'open','started_at':'2026-09-03T08:00:00+00:00','ended_at':None}}
            with mock.patch('ambient_transcriber.api.read_status',return_value={'running':True,'current_session_id':None}), mock.patch('ambient_transcriber.api.create_continue_session_command'), mock.patch('ambient_transcriber.api.get_session_command',return_value=completed):
                res=ApiApplication(c).dispatch('POST',f'/api/v1/sessions/{sid}/continue',body={'replace_active':False})
            self.assertEqual(res.status,200); self.assertEqual(res.body['id'],sid)

if __name__=='__main__': unittest.main()
