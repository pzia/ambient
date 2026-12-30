from __future__ import annotations
import json, tempfile, uuid, wave, difflib, re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from .media import clip_wav_ms
from .config import AppConfig
from .storage import connection,get_session,get_session_audio_archive,list_session_audio_archives,create_audio_reprocess_job,get_audio_reprocess_job,update_audio_reprocess_job,add_session_event,reconcile_session_speakers,mark_audio_reprocess_running,audio_reprocess_cancel_requested,finalize_audio_reprocess_cancel
from .util import now_iso
from .diarization import apply_diarization_to_payload
from .voiceprints import process_transcription_voiceprints
from .hallucination_guard import filter_response as filter_whisper_hallucinations

_ALLOWED_PROCESSING={"stt","diarization","full"}; _ALLOWED_STRATEGY={"append","replace","revision"}

def _session_ms(iso:str,session_start:str)->int:
    return max(0,round((datetime.fromisoformat(iso).timestamp()-datetime.fromisoformat(session_start).timestamp())*1000))

def _archive_bounds(archive:dict[str,Any],session:dict[str,Any])->tuple[int,int]:
    start=_session_ms(str(archive["started_at"]),str(session["started_at"])); return start,start+int(archive.get("duration_ms") or 0)

def plan_audio_reprocess(cfg:AppConfig,session_id:int,body:dict[str,Any])->dict[str,Any]:
    session=get_session(cfg.storage.database_path,session_id)
    if not session: raise KeyError("session")
    processing=str(body.get("processing") or "full").strip().lower(); strategy=str(body.get("strategy") or "append").strip().lower()
    if processing not in _ALLOWED_PROCESSING: raise ValueError("invalid_reprocess_processing")
    if strategy not in _ALLOWED_STRATEGY: raise ValueError("invalid_reprocess_strategy")
    archives=list_session_audio_archives(cfg.storage.database_path,session_id)
    requested_sources=body.get("source_keys")
    normalized_source_keys: list[str] | None = None
    if requested_sources is not None:
        if not isinstance(requested_sources,list) or not requested_sources:
            raise ValueError("invalid_reprocess_source_keys")
        normalized_source_keys=[str(x).strip() for x in requested_sources if str(x).strip()]
        if not normalized_source_keys:
            raise ValueError("invalid_reprocess_source_keys")
        wanted_sources=set(normalized_source_keys)
        def archive_source_key(a:dict[str,Any])->str:
            kind=str(a.get("source_kind") or ""); node=str(a.get("source_node") or "")
            return ("input:" if kind=="microphone" else "output:" if kind=="system-monitor" else "source:")+node
        archives=[a for a in archives if archive_source_key(a) in wanted_sources]
    requested=body.get("archive_ids")
    if requested is not None:
        if not isinstance(requested,list) or not requested: raise ValueError("invalid_audio_archive_ids")
        try: wanted={int(x) for x in requested}
        except (TypeError,ValueError): raise ValueError("invalid_audio_archive_ids")
        archives=[a for a in archives if int(a["id"]) in wanted]
        if {int(a["id"]) for a in archives}!=wanted: raise KeyError("session_audio")
    archives=[a for a in archives if a.get("state")!="deleted" and Path(str(a.get("audio_path") or "")).is_file()]
    if not archives: raise ValueError("session_audio_not_available")
    start=body.get("range_start_ms"); end=body.get("range_end_ms")
    try: start=max(0,int(start)) if start is not None else None; end=max(0,int(end)) if end is not None else None
    except (TypeError,ValueError): raise ValueError("invalid_reprocess_range")
    if start is not None and end is not None and end<=start: raise ValueError("invalid_reprocess_range")
    selected=[]; coverage=[]
    for a in archives:
        a0,a1=_archive_bounds(a,session); i0=max(a0,start if start is not None else a0); i1=min(a1,end if end is not None else a1)
        if i1<=i0: continue
        selected.append(a); coverage.append((i0,i1))
    if not selected: raise ValueError("reprocess_range_empty")
    eff_start=min(x[0] for x in coverage); eff_end=max(x[1] for x in coverage)
    with connection(cfg.storage.database_path) as con:
        affected=[int(r[0]) for r in con.execute("SELECT id FROM segments WHERE session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0 AND ended_at_ms>? AND started_at_ms<? ORDER BY id",(session_id,eff_start,eff_end)).fetchall()]
    if processing=="diarization":
        external=str(cfg.speaker.diarization.backend or "off").lower() not in {"off","none","disabled",""}
        moss=str(cfg.speech.backend or "") == "local_moss"
        if not external and not moss: raise ValueError("diarization_reprocess_unavailable")
    return {"session_id":session_id,"archive_ids":[int(a["id"]) for a in selected],"source_keys":normalized_source_keys,"processing":processing,"strategy":strategy,"range_start_ms":start,"range_end_ms":end,
            "effective_range":{"start_ms":eff_start,"end_ms":eff_end},"affected_segment_ids":affected,"affected_segment_count":len(affected),"destructive":processing in {"stt","full"} and strategy in {"replace","revision"},
            "will_add_segments":processing in {"stt","full"},"will_update_speakers":processing in {"diarization","full"}}

def request_audio_reprocess(cfg:AppConfig,session_id:int,body:dict[str,Any])->dict[str,Any]:
    plan=plan_audio_reprocess(cfg,session_id,body)
    if bool(body.get("dry_run",False)): return {"dry_run":True,"plan":plan}
    request={**plan,"idempotency_key":str(body.get("idempotency_key") or "").strip() or None}
    job_id=uuid.uuid4().hex
    return create_audio_reprocess_job(cfg.storage.database_path,job_id=job_id,session_id=session_id,request=request,idempotency_key=request["idempotency_key"])


def _dominant_speaker(intervals:list[dict[str,Any]],start_s:float,end_s:float)->str|None:
    scores={}
    for x in intervals:
        ov=max(0.0,min(end_s,float(x.get("end") or 0))-max(start_s,float(x.get("start") or 0)))
        sp=str(x.get("speaker") or "").strip()
        if ov>0 and sp:scores[sp]=scores.get(sp,0.0)+ov
    return max(scores,key=scores.get) if scores else None

def _norm_text(text:str)->str:
    return re.sub(r"\s+"," ",re.sub(r"[^\w\s]"," ",text.lower(),flags=re.UNICODE)).strip()

def _similar(left:str,right:str)->float:
    a=_norm_text(left); b=_norm_text(right)
    if not a or not b:return 0.0
    if min(len(a),len(b))>=12 and (a in b or b in a):return 1.0
    return difflib.SequenceMatcher(None,a,b).ratio()

def execute_audio_reprocess(cfg:AppConfig,backend:Any,diarizer:Any,job_id:str,*,engine_name:str)->dict[str,Any]:
    job=get_audio_reprocess_job(cfg.storage.database_path,job_id)
    if not job: raise KeyError("audio_reprocess_job")
    req=job["request"]; session=get_session(cfg.storage.database_path,int(job["session_id"]))
    if not session: raise KeyError("session")
    started = mark_audio_reprocess_running(cfg.storage.database_path, job_id)
    if str(started.get("state") or "") in {"cancelling", "cancelled"}:
        return finalize_audio_reprocess_cancel(
            cfg.storage.database_path, job_id,
            result={
                "job_id": job_id, "session_id": int(job["session_id"]),
                "processing": req["processing"], "strategy": req["strategy"],
                "archive_ids": req["archive_ids"],
                "created_segment_ids": [], "duplicate_segment_ids": [],
                "superseded_segment_ids": [], "updated_segment_ids": [],
                "warnings": ["job_cancelled_by_user"],
                "provenance": {"source": "retained-session-audio", "job_id": job_id},
            },
        ).get("result") or {}
    outputs=[]; speaker_updates=[]; archive_ids=req["archive_ids"]
    warnings:list[str]=[]
    temp_ctx=tempfile.TemporaryDirectory(prefix="ambient-reprocess-")
    try:
        tmp=temp_ctx.name
        for idx,aid in enumerate(archive_ids):
            if audio_reprocess_cancel_requested(cfg.storage.database_path, job_id):
                return finalize_audio_reprocess_cancel(
                    cfg.storage.database_path, job_id,
                    result={
                        "job_id": job_id, "session_id": int(job["session_id"]),
                        "processing": req["processing"], "strategy": req["strategy"],
                        "archive_ids": archive_ids,
                        "created_segment_ids": [], "duplicate_segment_ids": [],
                        "superseded_segment_ids": [], "updated_segment_ids": [],
                        "warnings": ["job_cancelled_by_user"],
                        "provenance": {"source": "retained-session-audio", "job_id": job_id},
                    },
                ).get("result") or {}
            archive=get_session_audio_archive(cfg.storage.database_path,int(aid))
            if not archive or int(archive["session_id"])!=int(job["session_id"]): raise KeyError("session_audio")
            src=Path(str(archive.get("audio_path") or ""))
            if not src.is_file(): raise FileNotFoundError(src)
            a0,a1=_archive_bounds(archive,session); r0=req.get("range_start_ms"); r1=req.get("range_end_ms"); i0=max(a0,int(r0) if r0 is not None else a0); i1=min(a1,int(r1) if r1 is not None else a1)
            if i1<=i0: continue
            clip_start=i0-a0; clip_end=i1-a0; audio=src
            if clip_start>0 or clip_end<int(archive.get("duration_ms") or 0):
                audio=Path(tmp)/f"{aid}.wav"; clip_wav_ms(src,audio,clip_start,clip_end)
            capture_started=(datetime.fromisoformat(str(session["started_at"]))+timedelta(milliseconds=i0)).isoformat()
            processing=req["processing"]
            if processing=="diarization" and str(cfg.speaker.diarization.backend or "off").lower() not in {"off","none","disabled",""}:
                intervals=diarizer.diarize(audio); speaker_updates.append((int(aid),i0,intervals))
            else:
                response=backend.transcribe(audio,model=cfg.speech.model,language=cfg.speech.language,response_format=cfg.speech.response_format)
                if not isinstance(response,dict): response={"text":str(response),"segments":[]}
                response, discarded = filter_whisper_hallucinations(
                    cfg, response=response, audio_path=audio, job_payload={}, stt_engine=engine_name
                )
                for item in discarded:
                    add_session_event(
                        cfg.storage.database_path, session_id=int(job["session_id"]),
                        event_type="stt_segment_discarded", detail={
                            "job_id": job_id, "reprocess_job_id": job_id,
                            "stt_engine": engine_name,
                            "source_kind": str(archive.get("source_kind") or "retained-audio"),
                            "source_node": str(archive.get("source_node") or "retained-audio"),
                            **item,
                        },
                    )
                if discarded:
                    warnings.append(f"whisper-hallucination-guard: {len(discarded)} segment(s) supprimé(s) sur archive {aid}")
                if processing=="stt":
                    response={**response,"segments":[{k:v for k,v in x.items() if k!="speaker"} for x in (response.get("segments") or []) if isinstance(x,dict)]}
                elif processing=="full":
                    segs=[x for x in (response.get("segments") or []) if isinstance(x,dict)]
                    if segs and str(cfg.speaker.diarization.backend or "off").lower() not in {"off","none","disabled",""} and diarizer.ready():
                        # External diarization refines turn boundaries even when
                        # the STT already emitted native speaker labels.
                        response=apply_diarization_to_payload(response,diarizer.diarize(audio))
                elif processing=="diarization":
                    intervals=[{"start":float(x.get("start") or 0),"end":float(x.get("end") or x.get("start") or 0),"speaker":x.get("speaker")} for x in (response.get("segments") or []) if isinstance(x,dict) and x.get("speaker")]
                    if not intervals: raise ValueError("diarization_reprocess_unavailable")
                    speaker_updates.append((int(aid),i0,intervals)); response=None
                if response is not None: outputs.append((int(aid),i0,capture_started,archive,response,audio))
            update_audio_reprocess_job(cfg.storage.database_path,job_id,progress=.1+.65*((idx+1)/max(1,len(archive_ids))))
            if audio_reprocess_cancel_requested(cfg.storage.database_path, job_id):
                return finalize_audio_reprocess_cancel(
                    cfg.storage.database_path, job_id,
                    result={
                        "job_id": job_id, "session_id": int(job["session_id"]),
                        "processing": req["processing"], "strategy": req["strategy"],
                        "archive_ids": archive_ids,
                        "created_segment_ids": [], "duplicate_segment_ids": [],
                        "superseded_segment_ids": [], "updated_segment_ids": [],
                        "warnings": ["job_cancelled_by_user"],
                        "provenance": {"source": "retained-session-audio", "job_id": job_id},
                    },
                ).get("result") or {}

        created=[]; superseded=[]; updated=[]; voiceprint_batches=[]; duplicate_ids=[]
        if audio_reprocess_cancel_requested(cfg.storage.database_path, job_id):
            return finalize_audio_reprocess_cancel(
                cfg.storage.database_path, job_id,
                result={
                    "job_id": job_id, "session_id": int(job["session_id"]),
                    "processing": req["processing"], "strategy": req["strategy"],
                    "archive_ids": archive_ids,
                    "created_segment_ids": [], "duplicate_segment_ids": [],
                    "superseded_segment_ids": [], "updated_segment_ids": [],
                    "warnings": ["job_cancelled_by_user"],
                    "provenance": {"source": "retained-session-audio", "job_id": job_id},
                },
            ).get("result") or {}
        with connection(cfg.storage.database_path) as con:
            affected_ids=[int(x) for x in req.get("affected_segment_ids") or []]
            new_revision=1
            if affected_ids:
                marks=','.join('?' for _ in affected_ids)
                new_revision=max(1,int(con.execute(f"SELECT COALESCE(max(revision),0)+1 FROM segments WHERE id IN ({marks})",affected_ids).fetchone()[0]))
            if req["strategy"] in {"replace","revision"} and req["processing"] in {"stt","full"}:
                ids=affected_ids
                if ids:
                    marks=','.join('?' for _ in ids); con.execute(f"UPDATE segments SET is_superseded=1,revision=revision+1 WHERE id IN ({marks})",ids); superseded=ids
            for aid,i0,capture_started,archive,response,audio in outputs:
                api_segments=response.get("segments") if isinstance(response,dict) else None
                if not isinstance(api_segments,list) or not api_segments:
                    text=str(response.get("text") or "").strip() if isinstance(response,dict) else ""; api_segments=[{"text":text,"start":0,"end":0}] if text else []
                batch_ids=[]; normalized_segments=[]
                for seg in api_segments:
                    text=str(seg.get("text") or "").strip()
                    if not text: continue
                    start_ms=i0+round(float(seg.get("start") or 0)*1000); end_ms=i0+round(float(seg.get("end") or seg.get("start") or 0)*1000); speaker=seg.get("speaker")
                    raw=(f"reprocess_{job_id}:{speaker}" if speaker else None); rev=new_revision if req["strategy"]=="revision" else 1
                    cur=con.execute("""INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,stt_engine,session_speaker,revision,created_at,reprocess_job_id,source_audio_archive_id)
                                      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                    (int(job["session_id"]),start_ms,max(start_ms,end_ms),str(archive.get("source_kind") or "retained-audio"),str(archive.get("source_node") or "retained-audio"),text,text,engine_name,raw,rev,now_iso(),job_id,aid))
                    new_id=int(cur.lastrowid); created.append(new_id); batch_ids.append(new_id); normalized_segments.append(seg)
                    candidates=con.execute("""SELECT id,COALESCE(refined_text,final_text,raw_text,'') text FROM segments
                                               WHERE session_id=? AND id<>? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0
                                                 AND ended_at_ms>=? AND started_at_ms<=? ORDER BY id DESC LIMIT 30""",
                                           (int(job["session_id"]),new_id,start_ms-1500,max(start_ms,end_ms)+1500)).fetchall()
                    for candidate in candidates:
                        if _similar(text,str(candidate["text"] or "")) >= float(cfg.daemon.deduplicate_similarity):
                            con.execute("UPDATE segments SET is_duplicate=1,duplicate_of_segment_id=? WHERE id=?",(int(candidate["id"]),new_id)); duplicate_ids.append(new_id); break
                if req["processing"]=="full" and batch_ids:
                    voiceprint_batches.append((Path(audio),batch_ids,{**response,"segments":normalized_segments},str(archive.get("source_kind") or "retained-audio")))
            for aid,base_ms,intervals in speaker_updates:
                # Only segments overlapping this retained-audio slice; human identity fields are preserved.
                max_end=max((float(x.get("end") or 0) for x in intervals),default=0.0); rows=con.execute("SELECT id,started_at_ms,ended_at_ms FROM segments WHERE session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0 AND ended_at_ms>? AND started_at_ms<?",(int(job["session_id"]),base_ms,base_ms+round(max_end*1000))).fetchall()
                for row in rows:
                    sp=_dominant_speaker(intervals,(int(row["started_at_ms"])-base_ms)/1000,(int(row["ended_at_ms"])-base_ms)/1000)
                    if not sp: continue
                    raw=f"reprocess_{job_id}:{sp}"; con.execute("UPDATE segments SET session_speaker=?,speaker_cluster=NULL,speaker_cluster_confidence=NULL,speaker_cluster_reason='retained-audio-reprocess',revision=revision+1,reprocess_job_id=?,source_audio_archive_id=? WHERE id=?",(raw,job_id,aid,int(row["id"]))); updated.append(int(row["id"]))

        committed_result={"job_id":job_id,"session_id":int(job["session_id"]),"processing":req["processing"],"strategy":req["strategy"],"archive_ids":archive_ids,"created_segment_ids":created,"duplicate_segment_ids":sorted(set(duplicate_ids)),"superseded_segment_ids":superseded,"updated_segment_ids":sorted(set(updated)),"warnings":warnings,"provenance":{"source":"retained-session-audio","job_id":job_id}}
        if audio_reprocess_cancel_requested(cfg.storage.database_path, job_id):
            cancelled = finalize_audio_reprocess_cancel(cfg.storage.database_path, job_id, result=committed_result)
            add_session_event(cfg.storage.database_path,session_id=int(job["session_id"]),event_type="transcript_changed",detail={"reason":"retained-audio-reprocess-cancelled","job_id":job_id})
            add_session_event(cfg.storage.database_path,session_id=int(job["session_id"]),event_type="speakers_changed",detail={"reason":"retained-audio-reprocess-cancelled","job_id":job_id})
            return cancelled.get("result") or committed_result

        # Once transcript mutation is durable, enrichment is best-effort: a local
        # identity-model failure must not turn a successful transcript rewrite into
        # an apparently failed/destructive job.
        try:
            reconcile_session_speakers(cfg.storage.database_path,int(job["session_id"]))
        except Exception as exc:
            warnings.append(f"speaker-reconcile: {exc}")
        if req["processing"]=="full" and bool(cfg.speaker.enabled):
            for audio,batch_ids,payload,source_kind in voiceprint_batches:
                if audio_reprocess_cancel_requested(cfg.storage.database_path, job_id):
                    committed_result["warnings"] = warnings
                    cancelled = finalize_audio_reprocess_cancel(cfg.storage.database_path, job_id, result=committed_result)
                    add_session_event(cfg.storage.database_path,session_id=int(job["session_id"]),event_type="transcript_changed",detail={"reason":"retained-audio-reprocess-cancelled","job_id":job_id})
                    add_session_event(cfg.storage.database_path,session_id=int(job["session_id"]),event_type="speakers_changed",detail={"reason":"retained-audio-reprocess-cancelled","job_id":job_id})
                    return cancelled.get("result") or committed_result
                eligible=[sid for sid in batch_ids if sid not in duplicate_ids]
                if not eligible: continue
                if len(eligible)!=len(batch_ids):
                    # Keep payload aligned with the corresponding non-duplicate ids.
                    keep={sid for sid in eligible}; pairs=[(sid,seg) for sid,seg in zip(batch_ids,payload.get("segments") or []) if sid in keep]
                    vp_ids=[sid for sid,_ in pairs]; vp_payload={**payload,"segments":[seg for _,seg in pairs]}
                else:
                    vp_ids=eligible; vp_payload=payload
                try:
                    process_transcription_voiceprints(
                        cfg.storage.database_path,audio,session_id=int(job["session_id"]),segment_ids=vp_ids,payload=vp_payload,source_kind=source_kind,
                        auto_match_threshold=float(cfg.speaker.auto_match_threshold),proposed_match_threshold=float(cfg.speaker.proposed_match_threshold),
                        auto_match_margin=float(cfg.speaker.auto_match_margin),proposed_match_margin=float(cfg.speaker.proposed_match_margin),
                        max_matching_refs_per_device=int(cfg.speaker.max_matching_refs_per_device),min_quality=float(cfg.speaker.min_quality),
                        backend=str(cfg.speaker.backend),neural_model=str(cfg.speaker.neural_model),neural_allow_download=bool(cfg.speaker.neural_allow_download),
                        neural_auto_match_threshold=float(cfg.speaker.neural_auto_match_threshold),neural_proposed_match_threshold=float(cfg.speaker.neural_proposed_match_threshold),
                        neural_weight=float(cfg.speaker.neural_weight),preview_samples_enabled=bool(cfg.speaker.preview_samples_enabled),
                        preview_sample_min_seconds=float(cfg.speaker.preview_sample_min_seconds),preview_sample_max_seconds=float(cfg.speaker.preview_sample_max_seconds),
                        preview_samples_per_cluster=int(cfg.speaker.preview_samples_per_cluster),
                        intra_session_recognition=bool(cfg.speaker.intra_session_recognition),
                        intra_session_match_confidence=float(cfg.speaker.intra_session_match_confidence),
                        intra_session_split_confidence=float(cfg.speaker.intra_session_split_confidence),
                        intra_session_match_margin=float(cfg.speaker.intra_session_match_margin),
                    )
                except Exception as exc:
                    warnings.append(f"voiceprints: {exc}")
        result={"job_id":job_id,"session_id":int(job["session_id"]),"processing":req["processing"],"strategy":req["strategy"],"archive_ids":archive_ids,"created_segment_ids":created,"duplicate_segment_ids":sorted(set(duplicate_ids)),"superseded_segment_ids":superseded,"updated_segment_ids":sorted(set(updated)),"warnings":warnings,"provenance":{"source":"retained-session-audio","job_id":job_id}}
        update_audio_reprocess_job(cfg.storage.database_path,job_id,state="completed",progress=1.0,result=result,completed=True)
        add_session_event(cfg.storage.database_path,session_id=int(job["session_id"]),event_type="transcript_changed",detail={"reason":"retained-audio-reprocess","job_id":job_id})
        add_session_event(cfg.storage.database_path,session_id=int(job["session_id"]),event_type="speakers_changed",detail={"reason":"retained-audio-reprocess","job_id":job_id})
        return result
    finally:
        temp_ctx.cleanup()
