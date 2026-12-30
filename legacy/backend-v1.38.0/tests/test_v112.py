from __future__ import annotations
import os, tempfile, unittest
from pathlib import Path
from unittest import mock
from datetime import datetime

from ambient_transcriber.config import AppConfig, ProviderConfig
from ambient_transcriber.storage import initialize_database, create_session, close_session, get_session, delete_session_business, create_speaker_profile, connection
from ambient_transcriber.daemon import DaemonState, SessionCoordinator
from ambient_transcriber.providers import OpenAICompatibleClient, ProviderError
from ambient_transcriber.voiceprints import duplicate_profile_candidates

class V112Tests(unittest.TestCase):
    def cfg(self, td):
        c=AppConfig(); c.storage.database_path=Path(td)/'db.sqlite3'; c.audio.temp_root=Path(td)/'runtime'; initialize_database(c.storage.database_path); return c

    def test_schema_v11(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(initialize_database(Path(td)/'db.sqlite3')['schema_version'],25)

    def test_explicit_session_boundary_requires_replace(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); st=DaemonState(); co=SessionCoordinator(cfg,st)
            first=co.explicit_create(title='A',replace_active=False,started_at=datetime.now().astimezone())
            with self.assertRaisesRegex(ValueError,'active_session_conflict'):
                co.explicit_create(title='B',replace_active=False,started_at=datetime.now().astimezone())
            second=co.explicit_create(title='B',replace_active=True,started_at=datetime.now().astimezone())
            self.assertEqual(get_session(cfg.storage.database_path,first['id'])['status'],'closed'); self.assertEqual(second['replaced_session_id'],first['id'])

    def test_delete_closed_session_preserves_confirmed_embedding_identity(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=create_session(cfg.storage.database_path,origin='live_capture',started_at='2026-08-27T10:00:00+02:00'); close_session(cfg.storage.database_path,sid)
            pid=create_speaker_profile(cfg.storage.database_path,display_name='Alexandre',status='confirmed')
            with connection(cfg.storage.database_path) as con:
                con.execute("INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,session_id,matching_eligible) VALUES (?,?,?,?,?,?,?,1)",(pid,b'[1,0]','portable-spectral-pitch-v1',1,'microphone','2026-08-27T10:00:00+02:00',sid))
            out=delete_session_business(cfg.storage.database_path,sid); self.assertTrue(out['deleted']); self.assertIsNone(get_session(cfg.storage.database_path,sid))
            with connection(cfg.storage.database_path) as con: row=con.execute('SELECT session_id FROM speaker_embeddings WHERE speaker_profile_id=?',(pid,)).fetchone()
            self.assertIsNotNone(row); self.assertIsNone(row[0])

    def test_auto_proxy_falls_back_only_on_network(self):
        pc=ProviderConfig(base_url='https://example.invalid',api_key_env='X',proxy_mode='auto',proxy_url_env='PXY',allow_direct_fallback=True)
        with mock.patch.dict(os.environ,{'X':'k','PXY':'http://proxy:3128'},clear=False):
            client=OpenAICompatibleClient(pc); calls=[]
            def fake(url,**kw):
                route='direct' if getattr(kw.get('opener'),'handlers',None) is not None and False else None
                calls.append(kw.get('opener'))
                if len(calls)==1: raise ProviderError('proxy down',kind='network')
                return {'data':[]}
            with mock.patch('ambient_transcriber.providers._request_json',side_effect=fake): self.assertEqual(client.list_models(),{'data':[]})
            self.assertEqual(len(calls),2); self.assertEqual(client.network_route_snapshot()['active_route'],'direct')

    def test_duplicate_candidates_are_suggestions_only(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); a=create_speaker_profile(cfg.storage.database_path,display_name='A',status='confirmed'); b=create_speaker_profile(cfg.storage.database_path,display_name='B',status='confirmed')
            with connection(cfg.storage.database_path) as con:
                for pid in (a,b): con.execute("INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,source_node,matching_eligible) VALUES (?,?,?,?,?,?,?,1)",(pid,b'[1.0,0.0]','portable-spectral-pitch-v1',1,'microphone','2026-08-27T10:00:00+02:00','mic'))
            items=duplicate_profile_candidates(cfg.storage.database_path,threshold=.9); self.assertEqual(items[0]['action'],'review-merge')
            with connection(cfg.storage.database_path) as con: self.assertEqual(con.execute("SELECT count(*) FROM speaker_profiles WHERE status='merged'").fetchone()[0],0)

if __name__=='__main__': unittest.main()
