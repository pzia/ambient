from __future__ import annotations

import json
import math
import threading
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from .storage import connection, ensure_database_ready, now_iso, add_speaker_embedding, add_speaker_observation, speaker_learning_generation
from .voiceprints import MODEL, cosine_similarity, decode_vector, encode_vector
from .speaker_neural import neural_model_id, neural_status, extract_neural_voiceprint


def recognition_status(path: Path, *, backend: str = "portable", neural_model: str = "wespeaker-resnet34", allow_download: bool = False) -> dict[str, Any]:
    ensure_database_ready(path)
    generation = speaker_learning_generation(path)
    with connection(path) as con:
        models=[dict(r) for r in con.execute(
            "SELECT model,count(*) AS embeddings,count(DISTINCT speaker_profile_id) AS profiles,count(DISTINCT COALESCE(source_node,source_kind,'unknown')) AS devices FROM speaker_embeddings WHERE COALESCE(matching_eligible,1)=1 AND COALESCE(learning_generation,0)>=? GROUP BY model ORDER BY embeddings DESC",
            (generation,),
        )]
        unresolved=[dict(r) for r in con.execute(
            "SELECT model,count(*) AS observations,count(DISTINCT session_id||':'||COALESCE(speaker_cluster,raw_speaker,'')) AS clusters FROM speaker_observations WHERE COALESCE(matching_eligible,1)=1 AND COALESCE(learning_generation,0)>=? GROUP BY model ORDER BY observations DESC",
            (generation,),
        )]
        calibrations=[dict(r) for r in con.execute("SELECT model,recommended_threshold,recommended_margin,same_pairs,different_pairs,cross_device_same_pairs,created_at FROM speaker_model_calibrations ORDER BY created_at DESC").fetchall()]
        excluded_samples=int(con.execute("SELECT count(*) FROM speaker_audio_samples WHERE COALESCE(learning_generation,0)<?",(generation,)).fetchone()[0])
        last_reset=con.execute("SELECT id,scope,generation_before,generation_after,result_json,created_at FROM speaker_learning_resets ORDER BY created_at DESC LIMIT 1").fetchone()
    reset = None
    if last_reset:
        reset=dict(last_reset)
        try:
            result = json.loads(str(reset.pop("result_json") or "{}"))
            if isinstance(result, dict):
                # Routine status exposes reset counters, never archived identity names.
                result.pop("retired_profiles", None)
                reset["result"] = result
            else:
                reset["result"] = {}
        except Exception:
            reset["result"] = {}
    return {"backend":backend,"portable_model":MODEL,"neural":neural_status(neural_model,allow_download=allow_download),"learning_generation":generation,"historical_samples_excluded":excluded_samples,"last_reset":reset,"models":models,"unresolved_models":unresolved,"calibrations":calibrations}


_RESET_LOCK = threading.RLock()


def _speaker_reset_plan(path: Path, scope: str) -> dict[str, Any]:
    scope = str(scope or "acoustic").strip().lower()
    if scope not in {"acoustic", "full"}:
        raise ValueError("invalid_speaker_reset_scope")
    ensure_database_ready(path)
    with connection(path) as con:
        generation = speaker_learning_generation(path)
        profiles = int(con.execute("SELECT count(*) FROM speaker_profiles WHERE status NOT IN ('merged','reset')").fetchone()[0])
        assignments = int(con.execute("SELECT count(*) FROM segments WHERE speaker_profile_id IS NOT NULL").fetchone()[0])
        batch_assignments = int(con.execute("SELECT count(*) FROM batch_transcription_segments WHERE speaker_profile_id IS NOT NULL").fetchone()[0])
        embeddings = int(con.execute("SELECT count(*) FROM speaker_embeddings WHERE COALESCE(matching_eligible,1)=1").fetchone()[0])
        observations = int(con.execute("SELECT count(*) FROM speaker_observations WHERE COALESCE(matching_eligible,1)=1").fetchone()[0])
        samples = int(con.execute("SELECT count(*) FROM speaker_audio_samples").fetchone()[0])
        aliases = int(con.execute("SELECT count(*) FROM session_speaker_aliases").fetchone()[0])
        calibrations = int(con.execute("SELECT count(*) FROM speaker_model_calibrations").fetchone()[0])
    return {
        "scope": scope,
        "generation_before": generation,
        "generation_after": generation + 1,
        "profiles_preserved": profiles if scope == "acoustic" else 0,
        "profiles_removed": 0 if scope == "acoustic" else profiles,
        "assignments_removed": 0 if scope == "acoustic" else assignments + batch_assignments,
        "embeddings_invalidated": embeddings,
        "observations_invalidated": observations,
        "samples_retained": samples,
        "samples_excluded_from_learning": samples,
        "calibrations_reset": calibrations,
        "aliases_removed": 0 if scope == "acoustic" else aliases,
        "restart_required": False,
        "restart_components": [],
    }


def reset_speaker_learning(path: Path, *, scope: str = "acoustic", dry_run: bool = True) -> dict[str, Any]:
    """Create a hard learning boundary without deleting session business data.

    Acoustic reset keeps human identities but invalidates every pre-reset acoustic
    proof. Full reset additionally retires active global profiles and clears their
    active assignments. Historical audio samples remain auditable but are tagged by
    generation, so normal reindex cannot silently resurrect pre-reset evidence.
    """
    with _RESET_LOCK:
        plan = _speaker_reset_plan(path, scope)
        if dry_run:
            return {"dry_run": True, **plan}
        reset_id = f"spr-{uuid.uuid4().hex}"
        now = now_iso()
        with connection(path) as con:
            # Recompute inside the write transaction so the reported counts match
            # the actual mutation boundary as closely as SQLite permits.
            generation_before = 0
            row = con.execute("SELECT value_json FROM runtime_settings WHERE key='speaker_learning_generation'").fetchone()
            if row:
                try: generation_before = max(0, int(json.loads(str(row[0]))))
                except Exception: generation_before = 0
            generation_after = generation_before + 1
            embeddings = con.execute("UPDATE speaker_embeddings SET matching_eligible=0 WHERE COALESCE(matching_eligible,1)=1").rowcount
            observations = con.execute("UPDATE speaker_observations SET matching_eligible=0 WHERE COALESCE(matching_eligible,1)=1").rowcount
            calibrations = con.execute("DELETE FROM speaker_model_calibrations").rowcount
            profiles_removed = assignments_removed = aliases_removed = 0
            profile_snapshot: list[dict[str, Any]] = []
            if plan["scope"] == "full":
                profile_snapshot = [dict(r) for r in con.execute(
                    "SELECT id,display_name,status FROM speaker_profiles WHERE status NOT IN ('merged','reset') ORDER BY id"
                ).fetchall()]
                profiles_removed = len(profile_snapshot)
                assignments_removed += con.execute(
                    "UPDATE segments SET speaker_profile_id=NULL,speaker_confidence=NULL,speaker_match_method='reset-full' WHERE speaker_profile_id IS NOT NULL"
                ).rowcount
                assignments_removed += con.execute(
                    "UPDATE batch_transcription_segments SET speaker_profile_id=NULL,speaker_confidence=NULL,speaker_match_method='reset-full' WHERE speaker_profile_id IS NOT NULL"
                ).rowcount
                aliases_removed = con.execute("DELETE FROM session_speaker_aliases").rowcount
                con.execute("DELETE FROM speaker_match_rejections")
                con.execute("DELETE FROM speaker_identity_suggestions")
                con.execute("DELETE FROM speaker_rematch_suggestions")
                con.execute(
                    "UPDATE speaker_profiles SET display_name=NULL,status='reset',reset_at=?,updated_at=? WHERE status NOT IN ('merged','reset')",
                    (now, now),
                )
            con.execute(
                "INSERT INTO runtime_settings(key,value_json,updated_at) VALUES ('speaker_learning_generation',?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                (json.dumps(generation_after), now),
            )
            samples = int(con.execute("SELECT count(*) FROM speaker_audio_samples").fetchone()[0])
            result = {
                "reset_id": reset_id,
                "scope": plan["scope"],
                "dry_run": False,
                "generation_before": generation_before,
                "generation_after": generation_after,
                "profiles_preserved": int(con.execute("SELECT count(*) FROM speaker_profiles WHERE status NOT IN ('merged','reset')").fetchone()[0]) if plan["scope"] == "acoustic" else 0,
                "profiles_removed": profiles_removed,
                "assignments_removed": assignments_removed,
                "embeddings_invalidated": embeddings,
                "observations_invalidated": observations,
                "samples_retained": samples,
                "samples_excluded_from_learning": samples,
                "calibrations_reset": calibrations,
                "aliases_removed": aliases_removed,
                "restart_required": False,
                "restart_components": [],
            }
            audit = dict(result)
            if profile_snapshot:
                audit["retired_profiles"] = profile_snapshot
            con.execute(
                "INSERT INTO speaker_learning_resets(id,scope,generation_before,generation_after,result_json,created_at) VALUES (?,?,?,?,?,?)",
                (reset_id, plan["scope"], generation_before, generation_after, json.dumps(audit, ensure_ascii=False), now),
            )
        return result


def _quantile(values: list[float], q: float) -> float | None:
    if not values: return None
    values=sorted(values); pos=(len(values)-1)*max(0.0,min(1.0,q)); lo=int(math.floor(pos)); hi=int(math.ceil(pos))
    if lo==hi: return float(values[lo])
    return float(values[lo]*(hi-pos)+values[hi]*(pos-lo))


def _best_threshold(same: list[float], diff: list[float]) -> tuple[float,float,float]:
    if not same or not diff: return (0.0,1.0,1.0)
    candidates=sorted(set(same+diff))
    if len(candidates)>1000:
        step=max(1,len(candidates)//1000); candidates=candidates[::step]
    best=(1e9,0.0,1.0,1.0)
    for t in candidates:
        frr=sum(1 for x in same if x<t)/len(same)
        far=sum(1 for x in diff if x>=t)/len(diff)
        err=(far+frr)/2
        if err<best[0]: best=(err,t,far,frr)
    return float(best[1]),float(best[2]),float(best[3])


def benchmark_speaker_model(path: Path, *, model: str = MODEL, max_pairs: int = 20000, persist: bool = True) -> dict[str, Any]:
    ensure_database_ready(path)
    generation = speaker_learning_generation(path)
    with connection(path) as con:
        rows=[dict(r) for r in con.execute(
            """SELECT e.id,e.speaker_profile_id,e.embedding,e.source_node,e.source_kind,e.session_id,e.audio_quality,p.display_name,p.status
               FROM speaker_embeddings e JOIN speaker_profiles p ON p.id=e.speaker_profile_id
               WHERE e.model=? AND COALESCE(e.matching_eligible,1)=1 AND COALESCE(e.learning_generation,0)>=?
                 AND p.status NOT IN ('merged','reset') ORDER BY e.id DESC""",(model,generation)
        )]
    by_profile: dict[int,list[dict[str,Any]]]=defaultdict(list)
    for r in rows:
        try: r["vector"]=decode_vector(r["embedding"])
        except Exception: continue
        by_profile[int(r["speaker_profile_id"])].append(r)
    same=[]; same_cross=[]; diff=[]
    ids=sorted(by_profile)
    for pid in ids:
        rs=by_profile[pid][:24]
        for i,a in enumerate(rs):
            for b in rs[i+1:]:
                sc=cosine_similarity(a["vector"],b["vector"]); same.append(sc)
                da=str(a.get("source_node") or a.get("source_kind") or "unknown"); db=str(b.get("source_node") or b.get("source_kind") or "unknown")
                if da!=db: same_cross.append(sc)
                if len(same)>=max_pairs: break
            if len(same)>=max_pairs: break
    # Deterministic bounded impostor pairs: compare first references of profile pairs.
    for i,pa in enumerate(ids):
        for pb in ids[i+1:]:
            for a in by_profile[pa][:4]:
                for b in by_profile[pb][:4]:
                    diff.append(cosine_similarity(a["vector"],b["vector"]))
                    if len(diff)>=max_pairs: break
                if len(diff)>=max_pairs: break
            if len(diff)>=max_pairs: break
        if len(diff)>=max_pairs: break
    threshold,far,frr=_best_threshold(same,diff)
    same_p05=_quantile(same,0.05); diff_p95=_quantile(diff,0.95)
    margin=max(0.01, min(0.12, ((same_p05 or threshold)-(diff_p95 or threshold))/3))
    result={
        "model":model,"profiles":len(by_profile),"embedding_count":sum(len(v) for v in by_profile.values()),
        "same_pairs":len(same),"different_pairs":len(diff),"cross_device_same_pairs":len(same_cross),
        "same_p05":None if same_p05 is None else round(same_p05,4),"same_median":None if not same else round(_quantile(same,0.5) or 0,4),
        "different_p95":None if diff_p95 is None else round(diff_p95,4),"different_median":None if not diff else round(_quantile(diff,0.5) or 0,4),
        "cross_device_same_p05":None if not same_cross else round(_quantile(same_cross,0.05) or 0,4),
        "recommended_threshold":round(threshold,4),"recommended_margin":round(margin,4),"far":round(far,4),"frr":round(frr,4),
        "sufficient":len(by_profile)>=2 and len(same)>=3 and len(diff)>=3,
    }
    if persist and result["sufficient"]:
        with connection(path) as con:
            con.execute(
                """INSERT INTO speaker_model_calibrations(model,recommended_threshold,recommended_margin,same_pairs,different_pairs,cross_device_same_pairs,result_json,created_at)
                   VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(model) DO UPDATE SET recommended_threshold=excluded.recommended_threshold,recommended_margin=excluded.recommended_margin,
                   same_pairs=excluded.same_pairs,different_pairs=excluded.different_pairs,cross_device_same_pairs=excluded.cross_device_same_pairs,result_json=excluded.result_json,created_at=excluded.created_at""",
                (model,result["recommended_threshold"],result["recommended_margin"],len(same),len(diff),len(same_cross),json.dumps(result,ensure_ascii=False),now_iso())
            )
    return result


def reindex_speaker_samples(path: Path, *, model: str = "wespeaker-resnet34", allow_download: bool = False, dry_run: bool = True, limit: int = 500) -> dict[str, Any]:
    ensure_database_ready(path)
    target_model=neural_model_id(model)
    status=neural_status(model,allow_download=allow_download)
    generation = speaker_learning_generation(path)
    with connection(path) as con:
        rows=[dict(r) for r in con.execute(
            """SELECT a.*,s.speaker_profile_id,s.speaker_cluster AS current_cluster,s.session_speaker,s.source_node,s.source_kind AS segment_source_kind
               FROM speaker_audio_samples a LEFT JOIN segments s ON s.id=a.segment_id
               WHERE a.segment_id IS NOT NULL AND COALESCE(a.learning_generation,0)>=? ORDER BY a.id DESC LIMIT ?""",(generation,max(1,int(limit)))
        )]
        existing={(int(r[0]),str(r[1])) for r in con.execute(
            "SELECT segment_id,model FROM speaker_embeddings WHERE segment_id IS NOT NULL AND COALESCE(matching_eligible,1)=1 AND COALESCE(learning_generation,0)>=? UNION SELECT segment_id,model FROM speaker_observations WHERE segment_id IS NOT NULL AND COALESCE(matching_eligible,1)=1 AND COALESCE(learning_generation,0)>=?",
            (generation,generation),
        )}
    eligible=[r for r in rows if (int(r["segment_id"]),target_model) not in existing and Path(str(r["audio_path"])).is_file()]
    if dry_run:
        return {"dry_run":True,"model":target_model,"ready":status["ready"],"sample_count":len(rows),"eligible":len(eligible),"status":status}
    if not status["ready"]:
        raise RuntimeError("speaker_neural_not_ready")
    embedded=profiles=observations=errors=0
    for r in eligible:
        try:
            vp=extract_neural_voiceprint(Path(str(r["audio_path"])),model=model,allow_download=allow_download)
            if vp is None: errors+=1; continue
            pid=r.get("speaker_profile_id")
            if pid is not None:
                add_speaker_embedding(path,profile_id=int(pid),embedding=encode_vector(vp.vector),model=vp.model,quality=vp.quality,
                    source_kind=str(r.get("segment_source_kind") or r.get("source_kind") or "sample"),segment_id=int(r["segment_id"]),session_id=int(r["session_id"]),
                    raw_speaker=str(r.get("session_speaker") or r.get("raw_speaker") or ""),duration_seconds=vp.duration_seconds,source_node=r.get("source_node"),matching_eligible=True)
                profiles+=1
            else:
                cluster=str(r.get("current_cluster") or r.get("speaker_cluster") or "")
                add_speaker_observation(path,session_id=int(r["session_id"]),segment_id=int(r["segment_id"]),speaker_cluster=cluster or None,
                    raw_speaker=str(r.get("session_speaker") or r.get("raw_speaker") or "unknown"),embedding=encode_vector(vp.vector),model=vp.model,quality=vp.quality,
                    source_kind=str(r.get("segment_source_kind") or r.get("source_kind") or "sample"),source_node=r.get("source_node"),duration_seconds=vp.duration_seconds)
                observations+=1
            embedded+=1
        except Exception:
            errors+=1
    return {"dry_run":False,"model":target_model,"eligible":len(eligible),"embedded":embedded,"profile_embeddings":profiles,"unresolved_observations":observations,"errors":errors}
