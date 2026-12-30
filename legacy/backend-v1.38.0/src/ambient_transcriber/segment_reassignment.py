from __future__ import annotations
import json, uuid
from pathlib import Path
from typing import Any
from .storage import connection, get_session, get_speaker_profile, ensure_database_ready, add_session_event
from .util import now_iso


def _next_manual_cluster(con, session_id:int)->str:
    labels={str(r[0]) for r in con.execute("SELECT label FROM session_speaker_clusters WHERE session_id=?",(session_id,)).fetchall()}
    labels|={str(r[0]) for r in con.execute("SELECT DISTINCT speaker_cluster FROM segments WHERE session_id=? AND speaker_cluster IS NOT NULL",(session_id,)).fetchall()}
    n=1
    while f"M{n}" in labels:n+=1
    return f"M{n}"


def reassign_speaker_segments(path:Path, session_id:int, *, segment_ids:list[int], target_speaker_cluster:str|None, target_profile_id:int|None)->dict[str,Any]:
    ensure_database_ready(path)
    if not get_session(path,session_id): raise KeyError("session")
    ids=[]
    try: ids=sorted(set(int(x) for x in segment_ids))
    except (TypeError,ValueError): raise ValueError("invalid_segment_ids")
    if not ids: raise ValueError("invalid_segment_ids")
    if target_profile_id is not None and not get_speaker_profile(path,int(target_profile_id)): raise KeyError("speaker_profile")
    op_id=uuid.uuid4().hex; now=now_iso()
    with connection(path) as con:
        marks=','.join('?' for _ in ids)
        rows=con.execute(f"SELECT * FROM segments WHERE id IN ({marks}) ORDER BY id",ids).fetchall()
        if len(rows)!=len(ids): raise KeyError("segment")
        if any(int(r["session_id"])!=session_id for r in rows): raise ValueError("mixed_session_segments")
        if any(int(r["is_superseded"] or 0) or int(r["is_duplicate"] or 0) for r in rows): raise ValueError("segment_superseded")
        source_clusters=sorted({str(r["speaker_cluster"] or r["session_speaker"] or "unknown") for r in rows})
        source_cluster=source_clusters[0] if len(source_clusters)==1 else None
        target=(str(target_speaker_cluster).strip() if target_speaker_cluster is not None else "") or _next_manual_cluster(con,session_id)
        existing=con.execute("SELECT id FROM session_speaker_clusters WHERE session_id=? AND label=?",(session_id,target)).fetchone()
        if target_speaker_cluster is not None and not existing:
            visible=con.execute("SELECT 1 FROM segments WHERE session_id=? AND speaker_cluster=? AND COALESCE(is_superseded,0)=0 LIMIT 1",(session_id,target)).fetchone()
            if not visible: raise KeyError("speaker_cluster")
        if not existing:
            cur=con.execute("INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",(session_id,target,now)); cluster_id=int(cur.lastrowid)
        else: cluster_id=int(existing[0])
        existing_profiles={int(r[0]) for r in con.execute("SELECT DISTINCT speaker_profile_id FROM segments WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id IS NOT NULL AND COALESCE(is_superseded,0)=0",(session_id,target)).fetchall()}
        target_other_count=int(con.execute(f"SELECT count(*) FROM segments WHERE session_id=? AND speaker_cluster=? AND COALESCE(is_superseded,0)=0 AND id NOT IN ({marks})",[session_id,target,*ids]).fetchone()[0])
        if target_profile_id is not None and ((existing_profiles and existing_profiles!={int(target_profile_id)}) or (target_other_count>0 and not existing_profiles)):
            raise ValueError("speaker_reassignment_conflict")
        inherited_profile=(next(iter(existing_profiles)) if len(existing_profiles)==1 else None)
        effective_profile=int(target_profile_id) if target_profile_id is not None else inherited_profile
        raw=f"manual-reassign:{op_id}:{target}"
        con.execute("INSERT INTO session_speaker_members(session_id,raw_speaker,cluster_id,confidence,evidence_json,updated_at) VALUES (?,?,?,?,?,?)",
                    (session_id,raw,cluster_id,1.0,json.dumps([{"reason":"manual-segment-reassignment","operation_id":op_id}],ensure_ascii=False),now))
        previous=[]
        for r in rows:
            previous.append({k:r[k] for k in ("id","session_speaker","speaker_cluster","speaker_cluster_confidence","speaker_cluster_reason","speaker_profile_id","speaker_confidence","speaker_match_method","revision")})
        emb_prev=[dict(x) for x in con.execute(f"SELECT id,speaker_profile_id,matching_eligible FROM speaker_embeddings WHERE segment_id IN ({marks})",ids).fetchall()]
        method="user-confirmed" if effective_profile is not None else "manual-reassigned-unresolved"
        con.execute(f"UPDATE segments SET session_speaker=?,speaker_cluster=?,speaker_cluster_confidence=1.0,speaker_cluster_reason='manual-segment-reassignment',speaker_profile_id=?,speaker_confidence=?,speaker_match_method=?,revision=revision+1 WHERE id IN ({marks})",
                    [raw,target,effective_profile,1.0 if effective_profile is not None else None,method,*ids])
        if effective_profile is not None:
            con.execute(f"UPDATE speaker_embeddings SET speaker_profile_id=?,matching_eligible=1 WHERE segment_id IN ({marks})",[effective_profile,*ids])
            con.execute("UPDATE speaker_profiles SET status='confirmed',updated_at=? WHERE id=?",(now,effective_profile))
            con.execute("DELETE FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id=?",(session_id,target,effective_profile))
        else:
            con.execute(f"UPDATE speaker_embeddings SET matching_eligible=0 WHERE segment_id IN ({marks})",ids)
        payload={"previous_segments":previous,"previous_embeddings":emb_prev,"manual_raw_speaker":raw,"created_cluster":not bool(existing),"expected_revision_by_segment":{str(r["id"]):int(r["revision"] or 0)+1 for r in rows}}
        con.execute("INSERT INTO speaker_segment_reassignment_operations(id,session_id,status,segment_ids_json,source_speaker_cluster,target_speaker_cluster,target_profile_id,payload_json,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (op_id,session_id,"active",json.dumps(ids),source_cluster,target,effective_profile,json.dumps(payload,ensure_ascii=False),now))
    add_session_event(path,session_id=session_id,event_type="transcript_changed",detail={"reason":"speaker-segment-reassignment","operation_id":op_id,"segment_ids":ids})
    add_session_event(path,session_id=session_id,event_type="speakers_changed",detail={"reason":"speaker-segment-reassignment","operation_id":op_id,"segment_ids":ids})
    return {"operation_id":op_id,"operation_type":"segment-speaker-reassignment","session_id":session_id,"segment_ids":ids,"source_speaker_cluster":source_cluster,"target_speaker_cluster":target,"target_profile_id":effective_profile,"undo_available":True}


def undo_speaker_segment_reassignment(path:Path, operation_id:str)->dict[str,Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        op=con.execute("SELECT * FROM speaker_segment_reassignment_operations WHERE id=?",(operation_id,)).fetchone()
        if not op: raise KeyError("operation")
        if op["status"]=="undone": return {"operation_id":operation_id,"undone":True,"idempotent":True,"undo_available":False}
        payload=json.loads(op["payload_json"] or "{}"); previous=payload.get("previous_segments") or []
        for prev in previous:
            row=con.execute("SELECT revision FROM segments WHERE id=?",(int(prev["id"]),)).fetchone()
            if not row or int(row[0] or 0)!=int(payload.get("expected_revision_by_segment",{}).get(str(prev["id"]),-1)): raise ValueError("speaker_reassignment_conflict")
        for prev in previous:
            con.execute("""UPDATE segments SET session_speaker=?,speaker_cluster=?,speaker_cluster_confidence=?,speaker_cluster_reason=?,speaker_profile_id=?,speaker_confidence=?,speaker_match_method=?,revision=revision+1 WHERE id=?""",
                        (prev.get("session_speaker"),prev.get("speaker_cluster"),prev.get("speaker_cluster_confidence"),prev.get("speaker_cluster_reason"),prev.get("speaker_profile_id"),prev.get("speaker_confidence"),prev.get("speaker_match_method"),int(prev["id"])))
        for emb in payload.get("previous_embeddings") or []:
            con.execute("UPDATE speaker_embeddings SET speaker_profile_id=?,matching_eligible=? WHERE id=?",(emb.get("speaker_profile_id"),emb.get("matching_eligible",1),int(emb["id"])))
        raw=payload.get("manual_raw_speaker")
        if raw: con.execute("DELETE FROM session_speaker_members WHERE session_id=? AND raw_speaker=?",(int(op["session_id"]),raw))
        if payload.get("created_cluster"):
            target=str(op["target_speaker_cluster"])
            used=con.execute("SELECT 1 FROM segments WHERE session_id=? AND speaker_cluster=? AND COALESCE(is_superseded,0)=0 LIMIT 1",(int(op["session_id"]),target)).fetchone()
            if not used: con.execute("DELETE FROM session_speaker_clusters WHERE session_id=? AND label=?",(int(op["session_id"]),target))
        con.execute("UPDATE speaker_segment_reassignment_operations SET status='undone',undone_at=? WHERE id=?",(now_iso(),operation_id))
        session_id=int(op["session_id"]); ids=[int(x["id"]) for x in previous]
    add_session_event(path,session_id=session_id,event_type="transcript_changed",detail={"reason":"speaker-segment-reassignment-undo","operation_id":operation_id,"segment_ids":ids})
    add_session_event(path,session_id=session_id,event_type="speakers_changed",detail={"reason":"speaker-segment-reassignment-undo","operation_id":operation_id,"segment_ids":ids})
    return {"operation_id":operation_id,"undone":True,"idempotent":False,"undo_available":False,"segment_ids":ids}


def list_speaker_segment_reassignments(path:Path,session_id:int,*,limit:int=100,offset:int=0,with_page:bool=False)->list[dict[str,Any]]|dict[str,Any]:
    ensure_database_ready(path)
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    with connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        total=int(con.execute("SELECT count(*) FROM speaker_segment_reassignment_operations WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
        rows=con.execute("SELECT * FROM speaker_segment_reassignment_operations WHERE session_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",(session_id,page_limit,page_offset)).fetchall()
    out=[]
    for r in rows:
        d=dict(r); d["segment_ids"]=json.loads(d.pop("segment_ids_json") or "[]"); d.pop("payload_json",None)
        d["operation_id"]=str(d.pop("id")); d["operation_type"]="segment-speaker-reassignment"; d["undo_available"]=d.get("status")=="active"; out.append(d)
    if with_page:return {"items":out,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return out

