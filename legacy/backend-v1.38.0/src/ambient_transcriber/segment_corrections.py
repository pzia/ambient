from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from .storage import connection, get_speaker_profile, ensure_database_ready, now_iso


def _next_manual_cluster(con, session_id: int) -> str:
    labels={str(r[0]) for r in con.execute("SELECT DISTINCT speaker_cluster FROM segments WHERE session_id=? AND speaker_cluster IS NOT NULL",(session_id,)).fetchall()}
    n=1
    while f"M{n}" in labels: n += 1
    return f"M{n}"


def split_segment(path: Path, segment_id: int, parts: list[dict[str, Any]]) -> dict[str, Any]:
    ensure_database_ready(path)
    if not isinstance(parts,list) or len(parts)<2 or len(parts)>8:
        raise ValueError("split_parts_count")
    clean=[]
    for p in parts:
        if not isinstance(p,dict) or not str(p.get("text") or "").strip(): raise ValueError("split_part_text")
        pid=p.get("speaker_profile_id")
        if pid is not None:
            try: pid=int(pid)
            except (TypeError,ValueError): raise ValueError("split_speaker_profile_id")
            if not get_speaker_profile(path,pid): raise KeyError("profile")
        clean.append({"text":str(p["text"]).strip(),"speaker_profile_id":pid,"speaker_cluster":str(p.get("speaker_cluster") or "").strip() or None})
    op_id=uuid.uuid4().hex
    with connection(path) as con:
        parent=con.execute("SELECT * FROM segments WHERE id=?",(segment_id,)).fetchone()
        if not parent: raise KeyError("segment")
        if int(parent["is_superseded"] or 0): raise ValueError("segment_already_superseded")
        session_id=int(parent["session_id"]); start=int(parent["started_at_ms"]); end=int(parent["ended_at_ms"]); duration=max(0,end-start)
        emb_ids=[int(r[0]) for r in con.execute("SELECT id FROM speaker_embeddings WHERE segment_id=? AND COALESCE(matching_eligible,1)=1",(segment_id,)).fetchall()]
        obs_ids=[int(r[0]) for r in con.execute("SELECT id FROM speaker_observations WHERE segment_id=? AND COALESCE(matching_eligible,1)=1",(segment_id,)).fetchall()]
        con.execute("UPDATE speaker_embeddings SET matching_eligible=0 WHERE segment_id=?",(segment_id,))
        con.execute("UPDATE speaker_observations SET matching_eligible=0 WHERE segment_id=?",(segment_id,))
        con.execute("UPDATE speaker_rematch_suggestions SET status='stale' WHERE session_id=? AND status='proposed'",(session_id,))
        weights=[max(1,len(x["text"])) for x in clean]; total=sum(weights); cumulative=0; child_ids=[]
        for idx,item in enumerate(clean):
            part_start=start + round(duration*cumulative/total)
            cumulative += weights[idx]
            part_end=end if idx==len(clean)-1 else start + round(duration*cumulative/total)
            cluster=item["speaker_cluster"] or _next_manual_cluster(con,session_id)
            pid=item["speaker_profile_id"]
            columns = [
                "session_id","started_at_ms","ended_at_ms","source_kind","source_node","raw_text","final_text","refined_text",
                "stt_engine","stt_confidence","session_speaker","speaker_profile_id","speaker_confidence","revision","content_hash","created_at",
                "speaker_cluster","speaker_cluster_confidence","speaker_cluster_reason","speaker_match_method","is_duplicate","is_superseded",
                "parent_segment_id","split_index","split_operation_id","timing_approximate"
            ]
            values = (
                session_id,part_start,max(part_start,part_end),parent["source_kind"],parent["source_node"],item["text"],item["text"],None,
                parent["stt_engine"],parent["stt_confidence"],None,pid,1.0 if pid is not None else None,1,None,now_iso(),cluster,1.0,
                "manual-intra-segment-split","user-confirmed" if pid is not None else "manual-split-unresolved",0,0,segment_id,idx,op_id,1
            )
            cur=con.execute(f"INSERT INTO segments({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", values)
            child_ids.append(int(cur.lastrowid))
        con.execute("UPDATE segments SET is_superseded=1,revision=revision+1 WHERE id=?",(segment_id,))
        payload={"parts":clean,"timing_approximate":True,"disabled_embedding_ids":emb_ids,"disabled_observation_ids":obs_ids}
        con.execute("INSERT INTO segment_split_operations(id,session_id,parent_segment_id,status,child_ids_json,payload_json,created_at) VALUES (?,?,?,?,?,?,?)",
                    (op_id,session_id,segment_id,"active",json.dumps(child_ids),json.dumps(payload,ensure_ascii=False),now_iso()))
    return {"operation_id":op_id,"session_id":session_id,"parent_segment_id":segment_id,"child_segment_ids":child_ids,"timing_approximate":True}


def undo_segment_split(path: Path, operation_id: str) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        op=con.execute("SELECT * FROM segment_split_operations WHERE id=?",(operation_id,)).fetchone()
        if not op: raise KeyError("segment_operation")
        if op["status"]=="undone":
            return {"operation_id":operation_id,"undone":True,"idempotent":True,"parent_segment_id":int(op["parent_segment_id"])}
        child_ids=[int(x) for x in json.loads(op["child_ids_json"] or "[]")]
        payload=json.loads(op["payload_json"] or "{}")
        if child_ids:
            marks=','.join('?' for _ in child_ids)
            changed=con.execute(f"SELECT count(*) FROM segments WHERE id IN ({marks}) AND COALESCE(is_superseded,0)<>0",child_ids).fetchone()[0]
            if int(changed): raise ValueError("segment_split_conflict")
            con.execute(f"DELETE FROM segments WHERE id IN ({marks})",child_ids)
        emb_ids=[int(x) for x in payload.get("disabled_embedding_ids",[])]
        obs_ids=[int(x) for x in payload.get("disabled_observation_ids",[])]
        if emb_ids:
            marks=','.join('?' for _ in emb_ids); con.execute(f"UPDATE speaker_embeddings SET matching_eligible=1 WHERE id IN ({marks})",emb_ids)
        if obs_ids:
            marks=','.join('?' for _ in obs_ids); con.execute(f"UPDATE speaker_observations SET matching_eligible=1 WHERE id IN ({marks})",obs_ids)
        con.execute("UPDATE segments SET is_superseded=0,revision=revision+1 WHERE id=?",(op["parent_segment_id"],))
        con.execute("UPDATE segment_split_operations SET status='undone',undone_at=? WHERE id=?",(now_iso(),operation_id))
    return {"operation_id":operation_id,"undone":True,"idempotent":False,"parent_segment_id":int(op["parent_segment_id"])}


def list_segment_split_operations(path: Path, session_id: int, *, limit:int|None=None, offset:int=0, with_page:bool=False) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_offset=max(0,int(offset))
    with connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        total=int(con.execute("SELECT count(*) FROM segment_split_operations WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
        sql="SELECT * FROM segment_split_operations WHERE session_id=? ORDER BY created_at DESC,id DESC"; params:list[Any]=[session_id]
        if limit is not None:
            page_limit=max(1,int(limit)); sql += " LIMIT ? OFFSET ?"; params.extend([page_limit,page_offset])
        else: page_limit=total if with_page else 0
        rows=con.execute(sql,params).fetchall()
    out=[]
    for r in rows:
        d=dict(r); d["child_segment_ids"]=json.loads(d.pop("child_ids_json") or "[]"); d["payload"]=json.loads(d.pop("payload_json") or "{}"); out.append(d)
    if with_page: return {"items":out,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return out

