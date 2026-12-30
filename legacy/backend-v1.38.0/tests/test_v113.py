from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.api_domain import transcript_segments
from ambient_transcriber.config import AppConfig
from ambient_transcriber.refinement import CallBudget, RefinementTruncated, _single_attempt
from ambient_transcriber.segment_corrections import split_segment, undo_segment_split
from ambient_transcriber.speaker_backoffice import legacy_prune_candidates, prune_legacy_profiles, rematch_session_speakers
from ambient_transcriber.storage import add_speaker_observation, connection, create_session, create_speaker_profile, initialize_database
from ambient_transcriber.voiceprints import MODEL, encode_vector


class _LengthNoContentClient:
    def chat_completion(self, **kwargs):
        return {"choices": [{"finish_reason": "length", "message": {"content": None}}]}


class V113Tests(unittest.TestCase):
    def cfg(self, td: str) -> AppConfig:
        cfg=AppConfig(); cfg.storage.database_path=Path(td)/"db.sqlite3"; cfg.audio.temp_root=Path(td)/"runtime"
        initialize_database(cfg.storage.database_path); return cfg

    def seed_segment(self, db: Path, sid: int, text: str="Bonjour. Merci.") -> int:
        with connection(db) as con:
            cur=con.execute("""INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,stt_engine,revision,created_at,speaker_cluster)
                               VALUES (?,?,?,?,?,?,?,?,1,'2026-08-28T10:00:00+02:00','S1')""",
                            (sid,1000,5000,'microphone','mic',text,text,'whisper'))
            return int(cur.lastrowid)

    def test_schema_v12(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(initialize_database(Path(td)/"db.sqlite3")["schema_version"],25)

    def test_manual_split_replaces_visible_parent_and_is_undoable(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=create_session(cfg.storage.database_path,origin='live_capture',started_at='2026-08-28T10:00:00+02:00')
            seg=self.seed_segment(cfg.storage.database_path,sid)
            alice=create_speaker_profile(cfg.storage.database_path,display_name='Alice',status='confirmed')
            bob=create_speaker_profile(cfg.storage.database_path,display_name='Bob',status='confirmed')
            out=split_segment(cfg.storage.database_path,seg,[{"text":"Bonjour.","speaker_profile_id":alice},{"text":"Merci.","speaker_profile_id":bob}])
            visible=transcript_segments(cfg.storage.database_path,sid)
            self.assertEqual([x['text'] for x in visible],["Bonjour.","Merci."])
            self.assertTrue(all(x['id'] != seg for x in visible)); self.assertTrue(all(x.get('timing_approximate') for x in visible))
            undo_segment_split(cfg.storage.database_path,out['operation_id'])
            visible=transcript_segments(cfg.storage.database_path,sid)
            self.assertEqual(len(visible),1); self.assertEqual(visible[0]['id'],seg)

    def test_rematch_uses_preserved_observations_without_assigning(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=create_session(cfg.storage.database_path,origin='live_capture',started_at='2026-08-28T10:00:00+02:00')
            seg=self.seed_segment(cfg.storage.database_path,sid)
            pid=create_speaker_profile(cfg.storage.database_path,display_name='Alice',status='confirmed')
            vector=[1.0,0.0,0.0]
            with connection(cfg.storage.database_path) as con:
                con.execute("INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,source_node,matching_eligible) VALUES (?,?,?,?,?,?,?,1)",(pid,encode_vector(vector),MODEL,1.0,'microphone','2026-08-28T10:00:00+02:00','mic2'))
            add_speaker_observation(cfg.storage.database_path,session_id=sid,segment_id=seg,speaker_cluster='S1',raw_speaker='chunk_1:SPEAKER_00',embedding=encode_vector(vector),model=MODEL,quality=1.0,source_kind='microphone',source_node='mic1',duration_seconds=4.0)
            out=rematch_session_speakers(cfg.storage.database_path,sid,threshold=.8,min_margin=.01,dry_run=False)
            self.assertEqual(out['items'][0]['candidate_profile_id'],pid)
            with connection(cfg.storage.database_path) as con:
                row=con.execute('SELECT speaker_profile_id FROM segments WHERE id=?',(seg,)).fetchone()
            self.assertIsNone(row[0])

    def test_legacy_prune_detaches_and_preserves_observation(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=create_session(cfg.storage.database_path,origin='live_capture',started_at='2026-08-28T10:00:00+02:00')
            seg=self.seed_segment(cfg.storage.database_path,sid)
            pid=create_speaker_profile(cfg.storage.database_path,status='unknown')
            with connection(cfg.storage.database_path) as con:
                con.execute("UPDATE segments SET speaker_profile_id=?,session_speaker='chunk_1:SPEAKER_00',speaker_match_method='voiceprint-new' WHERE id=?",(pid,seg))
                con.execute("INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,segment_id,session_id,raw_speaker,duration_seconds,source_node,matching_eligible) VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",(pid,encode_vector([1,0,0]),MODEL,1.0,'microphone','2026-08-28T10:00:00+02:00',seg,sid,'chunk_1:SPEAKER_00',4.0,'mic'))
            self.assertTrue(legacy_prune_candidates(cfg.storage.database_path,profile_ids=[pid])[0]['safe'])
            out=prune_legacy_profiles(cfg.storage.database_path,[pid],dry_run=False)
            self.assertEqual(out['deleted_profiles'],1); self.assertEqual(out['converted_observations'],1)
            with connection(cfg.storage.database_path) as con:
                self.assertIsNone(con.execute('SELECT speaker_profile_id FROM segments WHERE id=?',(seg,)).fetchone()[0])
                self.assertEqual(con.execute('SELECT count(*) FROM speaker_observations WHERE session_id=?',(sid,)).fetchone()[0],1)



    def test_split_disables_parent_acoustic_evidence_and_undo_restores_it(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=create_session(cfg.storage.database_path,origin='live_capture',started_at='2026-08-28T10:00:00+02:00')
            seg=self.seed_segment(cfg.storage.database_path,sid); pid=create_speaker_profile(cfg.storage.database_path,display_name='Alice',status='confirmed')
            with connection(cfg.storage.database_path) as con:
                cur=con.execute("INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,segment_id,session_id,source_node,matching_eligible) VALUES (?,?,?,?,?,?,?,?,?,1)",(pid,encode_vector([1,0,0]),MODEL,1.0,'microphone','2026-08-28T10:00:00+02:00',seg,sid,'mic'))
                emb_id=int(cur.lastrowid)
            obs_id=add_speaker_observation(cfg.storage.database_path,session_id=sid,segment_id=seg,speaker_cluster='S1',raw_speaker='chunk_1:SPEAKER_00',embedding=encode_vector([1,0,0]),model=MODEL,quality=1.0,source_kind='microphone',source_node='mic',duration_seconds=4.0)
            out=split_segment(cfg.storage.database_path,seg,[{'text':'Bonjour.'},{'text':'Merci.'}])
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute('SELECT matching_eligible FROM speaker_embeddings WHERE id=?',(emb_id,)).fetchone()[0],0)
                self.assertEqual(con.execute('SELECT matching_eligible FROM speaker_observations WHERE id=?',(obs_id,)).fetchone()[0],0)
            undo_segment_split(cfg.storage.database_path,out['operation_id'])
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute('SELECT matching_eligible FROM speaker_embeddings WHERE id=?',(emb_id,)).fetchone()[0],1)
                self.assertEqual(con.execute('SELECT matching_eligible FROM speaker_observations WHERE id=?',(obs_id,)).fetchone()[0],1)

    def test_api_split_and_iterative_rematch_accept(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=create_session(cfg.storage.database_path,origin='live_capture',started_at='2026-08-28T10:00:00+02:00')
            seg=self.seed_segment(cfg.storage.database_path,sid)
            alice=create_speaker_profile(cfg.storage.database_path,display_name='Alice',status='confirmed')
            app=ApiApplication(cfg)
            r=app.dispatch('POST',f'/api/v1/segments/{seg}/split',{'parts':[{'text':'Bonjour','speaker_profile_id':alice},{'text':'Merci'}]})
            self.assertEqual(r.status,201); self.assertEqual(len(r.body['child_segment_ids']),2)
            t=app.dispatch('GET',f'/api/v1/sessions/{sid}/transcript?view=segments'); self.assertEqual(len(t.body['items']),2)
            unknown=[x for x in t.body['items'] if x['speaker_profile_id'] is None][0]
            with connection(cfg.storage.database_path) as con:
                con.execute("INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,source_node,matching_eligible) VALUES (?,?,?,?,?,?,?,1)",(alice,encode_vector([1,0,0]),MODEL,1.0,'microphone','2026-08-28T10:00:00+02:00','mic2'))
            add_speaker_observation(cfg.storage.database_path,session_id=sid,segment_id=unknown['id'],speaker_cluster=unknown['speaker_cluster'],raw_speaker='manual',embedding=encode_vector([1,0,0]),model=MODEL,quality=1.0,source_kind='microphone',source_node='mic1',duration_seconds=2.0)
            rm=app.dispatch('POST',f'/api/v1/sessions/{sid}/speaker-rematch',{'threshold':0.8,'min_margin':0.01})
            self.assertEqual(rm.status,200); suggestion=rm.body['items'][0]; self.assertIn('id',suggestion)
            ac=app.dispatch('POST',f"/api/v1/sessions/{sid}/speaker-rematch-suggestions/{suggestion['id']}/accept",{})
            self.assertEqual(ac.status,200)
            t=app.dispatch('GET',f'/api/v1/sessions/{sid}/transcript?view=segments')
            matched=[x for x in t.body['items'] if x['id']==unknown['id']][0]; self.assertEqual(matched['speaker_profile_id'],alice)

    def test_refinement_length_with_null_content_triggers_split_signal(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); cfg.refinement.structured_output=False
            with self.assertRaises(RefinementTruncated):
                _single_attempt(_LengthNoContentClient(),cfg,'model',[{"id":1,"text":"bonjour","speaker":"S1"}],CallBudget(max_calls=2))

if __name__=='__main__': unittest.main()
