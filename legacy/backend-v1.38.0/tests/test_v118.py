from __future__ import annotations
import tempfile, wave
from pathlib import Path
from datetime import datetime, timezone, timedelta

from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.api_domain import speaker_profile_assignments
from ambient_transcriber.config import AppConfig
from ambient_transcriber.provider_quotas import quota_hints_from_headers, provider_quota_status
from ambient_transcriber.reprocessing import request_audio_reprocess, execute_audio_reprocess
from ambient_transcriber.segment_reassignment import reassign_speaker_segments, undo_speaker_segment_reassignment
from ambient_transcriber.storage import (
    initialize_database, create_session, close_session, connection, create_speaker_profile,
    create_session_audio_archive, update_session_audio_archive, get_audio_reprocess_job,
    upsert_provider_quota_snapshot,
)


def _wav(path: Path, seconds: float = 2.0, rate: int = 16000) -> None:
    frames = int(seconds*rate)
    with wave.open(str(path),'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(b'\0\0'*frames)


def _cfg(td: str) -> AppConfig:
    cfg=AppConfig(); cfg.storage.database_path=Path(td)/'db.sqlite3'; cfg.audio.temp_root=Path(td)/'runtime'; cfg.storage.retained_audio_path=Path(td)/'retained'; return cfg


def test_schema_and_contract_v118():
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td)
        assert initialize_database(cfg.storage.database_path)['schema_version']==25
        spec=_openapi_spec(); assert spec['info']['version']=='1.29.0'
        for path in ['/api/v1/provider-quotas','/api/v1/speakers/{profile_id}/assignments','/api/v1/sessions/{session_id}/audio/reprocess','/api/v1/audio-reprocess-jobs/{job_id}','/api/v1/sessions/{session_id}/speaker-segment-reassignments']:
            assert path in spec['paths']


def test_provider_quota_normalization_and_unknown():
    hints=quota_hints_from_headers({'x-ratelimit-limit-requests':'100','x-ratelimit-remaining-requests':'9','x-ratelimit-reset-requests':'60s'})
    assert hints[0]['unit']=='requests' and hints[0]['used']==91 and hints[0]['status']=='warning' and hints[0]['resets_at']
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td); initialize_database(cfg.storage.database_path)
        unknown=provider_quota_status(cfg)['items']; assert any(x['service']=='stt' and x['status']=='unknown' for x in unknown)
        upsert_provider_quota_snapshot(cfg.storage.database_path,provider_name='main',service='stt',unit='requests',used=100,quota_limit=100,remaining=0,resets_at=None,status='exhausted')
        status=provider_quota_status(cfg)['items']; row=next(x for x in status if x['service']=='stt' and x.get('unit')=='requests'); assert row['remaining']==0 and row['status']=='exhausted'


def test_speaker_assignments_and_targeted_reassignment_undo():
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td); db=cfg.storage.database_path; initialize_database(db)
        start=datetime.now(timezone.utc).isoformat(); sid=create_session(db,origin='live_capture',started_at=start,title='Réunion')
        p1=create_speaker_profile(db,display_name='Catherine',status='confirmed'); p2=create_speaker_profile(db,display_name='Jean',status='confirmed')
        with connection(db) as con:
            con.execute("INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",(sid,'S1',start))
            cid=int(con.execute("SELECT id FROM session_speaker_clusters WHERE session_id=? AND label='S1'",(sid,)).fetchone()[0])
            con.execute("INSERT INTO session_speaker_members(session_id,raw_speaker,cluster_id,confidence,evidence_json,updated_at) VALUES (?,?,?,?,?,?)",(sid,'raw:S1',cid,1.0,'[]',start))
            for i,text in enumerate(['Bonjour','Je ne suis pas d’accord','Merci']):
                con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,session_speaker,speaker_cluster,speaker_profile_id,speaker_confidence,speaker_match_method,revision,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(sid,i*1000,(i+1)*1000,'microphone','mic',text,text,'raw:S1','S1',p1,1.0,'user-confirmed',1,start))
            con.execute("INSERT INTO speaker_match_rejections(session_id,speaker_cluster,speaker_profile_id,reason,created_at,updated_at) VALUES (?,?,?,?,?,?)",(sid,'S1',p2,'user-unidentified',start,start))
        assignments=speaker_profile_assignments(db,p1,limit=10,offset=0); assert assignments and assignments['page']['total']==1 and assignments['items'][0]['segment_count']==3 and assignments['items'][0]['provenance']=='human'
        ids=[x[0] for x in connection_rows(db,"SELECT id FROM segments ORDER BY id")]
        result=reassign_speaker_segments(db,sid,segment_ids=[ids[1]],target_speaker_cluster=None,target_profile_id=p2)
        assert result['target_speaker_cluster']=='M1' and result['target_profile_id']==p2
        with connection(db) as con:
            rows=con.execute("SELECT id,speaker_cluster,speaker_profile_id FROM segments ORDER BY id").fetchall()
        assert [r['speaker_cluster'] for r in rows]==['S1','M1','S1']; assert rows[1]['speaker_profile_id']==p2; assert rows[0]['speaker_profile_id']==p1
        undo=undo_speaker_segment_reassignment(db,result['operation_id']); assert undo['undone'] and not undo['idempotent']
        undo2=undo_speaker_segment_reassignment(db,result['operation_id']); assert undo2['idempotent']
        with connection(db) as con: clusters=[r[0] for r in con.execute("SELECT speaker_cluster FROM segments ORDER BY id")]
        assert clusters==['S1','S1','S1']
        app=ApiApplication(cfg); api=app.dispatch('GET',f'/api/v1/speakers/{p1}/assignments'); assert api.status==200
        history=app.dispatch('GET',f'/api/v1/sessions/{sid}/speaker-segment-reassignments'); assert history.status==200 and history.body['items'][0]['operation_id']==result['operation_id'] and history.body['items'][0]['operation_type']=='segment-speaker-reassignment'


def connection_rows(db:Path,sql:str):
    with connection(db) as con: return con.execute(sql).fetchall()


class FakeBackend:
    def ready(self): return True
    def snapshot(self): return {'ready':True}
    def transcribe(self,audio_path:Path,*,model:str,language:str,response_format:str):
        return {'text':'Nouvelle transcription','segments':[{'start':0.0,'end':1.5,'text':'Nouvelle transcription','speaker':'S01'}]}

class OffDiarizer:
    def ready(self): return False
    def snapshot(self): return {'ready':False}


def test_retained_audio_reprocess_dry_run_job_and_provenance():
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td); db=cfg.storage.database_path; initialize_database(db)
        start=datetime.now(timezone.utc).replace(microsecond=0); sid=create_session(db,origin='live_capture',started_at=start.isoformat(),title='Audio')
        wav=Path(td)/'session.wav'; _wav(wav,2.0)
        aid=create_session_audio_archive(db,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(wav),started_at=start.isoformat())
        update_session_audio_archive(db,aid,ended_at=(start+timedelta(seconds=2)).isoformat(),duration_ms=2000,size_bytes=wav.stat().st_size,state='retained')
        with connection(db) as con:
            con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,revision,created_at) VALUES (?,?,?,?,?,?,?,?,?)",(sid,0,1800,'microphone','mic','Ancien','Ancien',1,start.isoformat()))
        dry=request_audio_reprocess(cfg,sid,{'archive_ids':[aid],'processing':'full','strategy':'replace','dry_run':True}); assert dry['plan']['affected_segment_count']==1 and dry['plan']['destructive']
        job=request_audio_reprocess(cfg,sid,{'archive_ids':[aid],'processing':'full','strategy':'replace','idempotency_key':'same'}); assert job['state']=='pending'
        same=request_audio_reprocess(cfg,sid,{'archive_ids':[aid],'processing':'full','strategy':'replace','idempotency_key':'same'}); assert same['id']==job['id']
        result=execute_audio_reprocess(cfg,FakeBackend(),OffDiarizer(),job['id'],engine_name='fake:reprocess'); assert result['created_segment_ids'] and result['superseded_segment_ids']
        final=get_audio_reprocess_job(db,job['id']); assert final['state']=='completed' and final['progress']==1.0
        with connection(db) as con:
            old=con.execute("SELECT is_superseded FROM segments WHERE raw_text='Ancien'").fetchone(); new=con.execute("SELECT reprocess_job_id,source_audio_archive_id,session_speaker FROM segments WHERE raw_text='Nouvelle transcription'").fetchone()
        assert old[0]==1 and new[0]==job['id'] and new[1]==aid and str(new[2]).startswith('reprocess_')
        app=ApiApplication(cfg); r=app.dispatch('GET',f'/api/v1/audio-reprocess-jobs/{job["id"]}'); assert r.status==200 and r.body['state']=='completed'


def test_reprocess_append_marks_duplicate_and_transcript_exposes_provenance():
    from ambient_transcriber.api_domain import transcript_segments
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td); cfg.speaker.enabled=False; db=cfg.storage.database_path; initialize_database(db)
        start=datetime.now(timezone.utc).replace(microsecond=0); sid=create_session(db,origin='live_capture',started_at=start.isoformat(),title='Append')
        wav=Path(td)/'session.wav'; _wav(wav,2.0)
        aid=create_session_audio_archive(db,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(wav),started_at=start.isoformat())
        update_session_audio_archive(db,aid,ended_at=(start+timedelta(seconds=2)).isoformat(),duration_ms=2000,size_bytes=wav.stat().st_size,state='retained')
        with connection(db) as con:
            old_id=int(con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,revision,created_at) VALUES (?,?,?,?,?,?,?,?,?)",(sid,0,1500,'microphone','mic','Nouvelle transcription','Nouvelle transcription',1,start.isoformat())).lastrowid)
        job=request_audio_reprocess(cfg,sid,{'archive_ids':[aid],'processing':'full','strategy':'append','idempotency_key':'append-dup'})
        result=execute_audio_reprocess(cfg,FakeBackend(),OffDiarizer(),job['id'],engine_name='fake:reprocess')
        assert len(result['created_segment_ids'])==1 and result['duplicate_segment_ids']==result['created_segment_ids']
        new_id=result['created_segment_ids'][0]
        with connection(db) as con:
            row=con.execute("SELECT is_duplicate,duplicate_of_segment_id,reprocess_job_id,source_audio_archive_id FROM segments WHERE id=?",(new_id,)).fetchone()
        assert row['is_duplicate']==1 and row['duplicate_of_segment_id']==old_id and row['reprocess_job_id']==job['id'] and row['source_audio_archive_id']==aid
        visible=transcript_segments(db,sid); assert [x['id'] for x in visible]==[old_id]
        all_rows=transcript_segments(db,sid,include_duplicates=True); created=next(x for x in all_rows if x['id']==new_id)
        assert created['reprocess_job_id']==job['id'] and created['source_audio_archive_id']==aid
        api=ApiApplication(cfg).dispatch('GET',f'/api/v1/sessions/{sid}/transcript?view=segments&include_duplicates=true')
        assert api.status==200 and any(x['id']==new_id and x['reprocess_job_id']==job['id'] for x in api.body['items'])


def test_full_reprocess_invokes_voiceprint_pipeline(monkeypatch):
    import ambient_transcriber.reprocessing as rp
    calls=[]
    monkeypatch.setattr(rp,'process_transcription_voiceprints',lambda *args,**kwargs: calls.append((args,kwargs)) or {'assigned':0})
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td); cfg.speaker.enabled=True; db=cfg.storage.database_path; initialize_database(db)
        start=datetime.now(timezone.utc).replace(microsecond=0); sid=create_session(db,origin='live_capture',started_at=start.isoformat(),title='Full')
        wav=Path(td)/'session.wav'; _wav(wav,2.0)
        aid=create_session_audio_archive(db,session_id=sid,stream_id=None,source_kind='microphone',source_node='mic',audio_path=str(wav),started_at=start.isoformat())
        update_session_audio_archive(db,aid,ended_at=(start+timedelta(seconds=2)).isoformat(),duration_ms=2000,size_bytes=wav.stat().st_size,state='retained')
        job=request_audio_reprocess(cfg,sid,{'archive_ids':[aid],'processing':'full','strategy':'replace'})
        result=execute_audio_reprocess(cfg,FakeBackend(),OffDiarizer(),job['id'],engine_name='fake:reprocess')
        assert result['created_segment_ids'] and not result['warnings']
        assert len(calls)==1
        args,kwargs=calls[0]
        assert Path(args[1]).is_file()  # temp clip/source remains available during voiceprint extraction
        assert kwargs['session_id']==sid and kwargs['segment_ids']==result['created_segment_ids']


def test_provider_quota_period_is_explicitly_unknown_when_not_published():
    with tempfile.TemporaryDirectory() as td:
        cfg=_cfg(td); initialize_database(cfg.storage.database_path)
        upsert_provider_quota_snapshot(cfg.storage.database_path,provider_name='main',service='stt',unit='requests',used=1,quota_limit=10,remaining=9,resets_at=None,status='ok')
        row=next(x for x in provider_quota_status(cfg)['items'] if x['service']=='stt' and x.get('unit')=='requests')
        assert 'period' in row and row['period'] is None
        assert 'source' not in row and 'observed_at' not in row and 'detail_json' not in row
