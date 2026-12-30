from __future__ import annotations

import json
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from .storage import connection, get_session, ensure_database_ready, now_iso, rejected_profiles_for_cluster
from .voiceprints import MODEL, _profile_scores, decode_vector, _normalized_model_confidence


def _latest_text_scores(con, session_id: int) -> dict[tuple[str, int], float]:
    rows = con.execute(
        """SELECT speaker_cluster,candidate_profile_id,text_score,MAX(created_at) AS created_at
           FROM speaker_identity_suggestions
           WHERE session_id=? AND candidate_profile_id IS NOT NULL
           GROUP BY speaker_cluster,candidate_profile_id""",
        (session_id,),
    ).fetchall()
    return {(str(r[0]), int(r[1])): float(r[2] or 0.0) for r in rows}


def rematch_session_speakers(
    path: Path,
    session_id: int,
    *,
    threshold: float = 0.90,
    min_margin: float = 0.015,
    dry_run: bool = False,
    max_refs_per_device: int = 2,
) -> dict[str, Any]:
    """Re-score unresolved session speakers against enriched global profiles.

    Human decisions remain authoritative: rejections are excluded and results are
    suggestions only. No segment/profile assignment is changed here.
    """
    ensure_database_ready(path)
    if not get_session(path, session_id):
        raise KeyError("session")
    with connection(path) as con:
        obs_rows = con.execute(
            """SELECT * FROM speaker_observations
               WHERE session_id=? AND speaker_cluster IS NOT NULL AND speaker_cluster<>'' AND COALESCE(matching_eligible,1)=1
               ORDER BY speaker_cluster,id""",
            (session_id,),
        ).fetchall()
        text_scores = _latest_text_scores(con, session_id)
        calibrations = {str(r["model"]): dict(r) for r in con.execute("SELECT * FROM speaker_model_calibrations").fetchall()}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in obs_rows:
        grouped[str(row["speaker_cluster"])].append(dict(row))

    run_id = uuid.uuid4().hex
    suggestions: list[dict[str, Any]] = []
    for cluster, observations in sorted(grouped.items()):
        rejected = rejected_profiles_for_cluster(path, session_id, cluster)
        per_profile: dict[int, list[float]] = defaultdict(list)
        devices: dict[int, set[str]] = defaultdict(set)
        for obs in observations:
            try:
                vector = decode_vector(obs["embedding"])
            except Exception:
                continue
            model = str(obs.get("model") or MODEL)
            cal = calibrations.get(model)
            proposed = float(cal["recommended_threshold"]) if cal else (0.50 if model.startswith("speakeronnx:") else 0.94)
            auto = min(0.98, proposed + 0.15) if model.startswith("speakeronnx:") else max(0.975, proposed + 0.02)
            for pid, score, evidence in _profile_scores(
                path, vector, model=model, excluded_profile_ids=rejected, max_refs_per_device=max_refs_per_device,
            )[:5]:
                normalized = _normalized_model_confidence(float(score), proposed, auto)
                # Store comparable confidence, not raw cosine from heterogeneous models.
                per_profile[int(pid)].append(float(normalized))
                for device in (evidence.get("device_best") or {}): devices[int(pid)].add(str(device))
        ranked: list[tuple[int, float, float | None, float]] = []
        for pid, scores in per_profile.items():
            if not scores:
                continue
            scores = sorted(scores, reverse=True)
            acoustic = sum(scores[: min(4, len(scores))]) / min(4, len(scores))
            text_score = text_scores.get((cluster, pid))
            combined = acoustic if text_score is None else min(1.0, 0.78 * acoustic + 0.22 * text_score + 0.01)
            ranked.append((pid, acoustic, text_score, combined))
        ranked.sort(key=lambda x: x[3], reverse=True)
        if not ranked:
            continue
        best = ranked[0]
        second = ranked[1][3] if len(ranked) > 1 else -1.0
        margin = best[3] - second
        if best[3] < float(threshold) or margin < float(min_margin):
            continue
        item = {
            "run_id": run_id,
            "session_id": session_id,
            "speaker_cluster": cluster,
            "candidate_profile_id": int(best[0]),
            "acoustic_score": round(float(best[1]), 4),
            "text_score": None if best[2] is None else round(float(best[2]), 4),
            "combined_score": round(float(best[3]), 4),
            "margin": round(float(margin), 4),
            "observation_count": len(observations),
            "device_count": len(devices.get(int(best[0]), set())),
            "status": "proposed",
            "evidence": {
                "rejected_profile_ids": sorted(rejected),
                "scored_observations": len(per_profile[int(best[0])]),
                "text_context_used": best[2] is not None,
            },
        }
        suggestions.append(item)

    if not dry_run:
        with connection(path) as con:
            con.execute("UPDATE speaker_rematch_suggestions SET status='stale' WHERE session_id=? AND status='proposed'", (session_id,))
            for item in suggestions:
                created_at=now_iso()
                cur=con.execute(
                    """INSERT INTO speaker_rematch_suggestions(
                         run_id,session_id,speaker_cluster,candidate_profile_id,acoustic_score,text_score,combined_score,
                         margin,observation_count,device_count,evidence_json,status,created_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        item["run_id"], item["session_id"], item["speaker_cluster"], item["candidate_profile_id"],
                        item["acoustic_score"], item["text_score"], item["combined_score"], item["margin"],
                        item["observation_count"], item["device_count"], json.dumps(item["evidence"], ensure_ascii=False),
                        "proposed", created_at,
                    ),
                )
                item["id"]=int(cur.lastrowid); item["created_at"]=created_at
    return {
        "session_id": session_id,
        "run_id": run_id,
        "dry_run": bool(dry_run),
        "unresolved_clusters": len(grouped),
        "suggestion_count": len(suggestions),
        "items": suggestions,
    }


def list_rematch_suggestions(path: Path, session_id: int, *, current_only: bool = True) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    if not get_session(path, session_id):
        raise KeyError("session")
    where = " AND r.status='proposed'" if current_only else ""
    with connection(path) as con:
        rows = con.execute(
            f"""SELECT r.*,p.display_name AS candidate_display_name,p.status AS candidate_profile_status
                FROM speaker_rematch_suggestions r
                JOIN speaker_profiles p ON p.id=r.candidate_profile_id
                WHERE r.session_id=?{where}
                ORDER BY r.combined_score DESC,r.id DESC""",
            (session_id,),
        ).fetchall()
    out=[]
    for row in rows:
        item=dict(row)
        try: item["evidence"]=json.loads(item.pop("evidence_json") or "{}")
        except Exception: item["evidence"]={}
        out.append(item)
    return out


def rematch_all_unresolved(path: Path, *, threshold: float = 0.90, min_margin: float = 0.015, dry_run: bool = False) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        session_ids=[int(r[0]) for r in con.execute("SELECT DISTINCT session_id FROM speaker_observations ORDER BY session_id DESC").fetchall()]
    runs=[]
    total=0
    for sid in session_ids:
        result=rematch_session_speakers(path,sid,threshold=threshold,min_margin=min_margin,dry_run=dry_run)
        runs.append({"session_id":sid,"suggestion_count":result["suggestion_count"]})
        total += int(result["suggestion_count"])
    return {"dry_run":bool(dry_run),"sessions_scanned":len(session_ids),"suggestion_count":total,"sessions":runs}


def legacy_prune_candidates(path: Path, *, profile_ids: list[int] | None = None) -> list[dict[str, Any]]:
    """Return only profiles safe enough for explicit human-reviewed legacy pruning."""
    ensure_database_ready(path)
    clauses=["p.status='unknown'", "COALESCE(TRIM(p.display_name),'')=''", "p.merged_into_profile_id IS NULL"]
    params: list[Any]=[]
    if profile_ids:
        marks=','.join('?' for _ in profile_ids); clauses.append(f"p.id IN ({marks})"); params.extend(int(x) for x in profile_ids)
    with connection(path) as con:
        rows=con.execute(
            f"""SELECT p.id,p.created_at,p.updated_at,
                       (SELECT count(*) FROM segments s WHERE s.speaker_profile_id=p.id) AS segment_count,
                       (SELECT count(*) FROM speaker_embeddings e WHERE e.speaker_profile_id=p.id) AS embedding_count,
                       (SELECT count(*) FROM speaker_operations o WHERE (o.source_profile_id=p.id OR o.target_profile_id=p.id OR o.created_profile_id=p.id)) AS operation_count,
                       (SELECT count(*) FROM segments s WHERE s.speaker_profile_id=p.id AND COALESCE(s.speaker_match_method,'') IN ('user-confirmed','user-split','user-undo-split')) AS human_segment_count
                FROM speaker_profiles p WHERE {' AND '.join(clauses)} ORDER BY p.id""",
            params,
        ).fetchall()
    return [dict(r) | {"safe": int(r["operation_count"] or 0)==0 and int(r["human_segment_count"] or 0)==0} for r in rows]


def prune_legacy_profiles(path: Path, profile_ids: list[int], *, dry_run: bool = True) -> dict[str, Any]:
    ids=sorted({int(x) for x in profile_ids})
    candidates={int(x["id"]):x for x in legacy_prune_candidates(path,profile_ids=ids)}
    missing=[x for x in ids if x not in candidates]
    unsafe=[x for x in ids if x in candidates and not candidates[x]["safe"]]
    if missing: raise ValueError("speaker_prune_not_eligible:"+','.join(map(str,missing)))
    if unsafe: raise ValueError("speaker_prune_protected:"+','.join(map(str,unsafe)))
    if dry_run:
        return {"dry_run":True,"profile_ids":ids,"items":[candidates[x] for x in ids]}
    converted=0; detached=0
    with connection(path) as con:
        for pid in ids:
            emb_rows=con.execute(
                """SELECT e.*,s.speaker_cluster,s.session_speaker FROM speaker_embeddings e
                   LEFT JOIN segments s ON s.id=e.segment_id WHERE e.speaker_profile_id=?""",(pid,)
            ).fetchall()
            for e in emb_rows:
                if e["session_id"] is None or e["segment_id"] is None:
                    continue
                cluster=str(e["speaker_cluster"] or "").strip()
                raw=str(e["raw_speaker"] or e["session_speaker"] or "").strip()
                if not cluster or not raw:
                    continue
                con.execute(
                    """INSERT INTO speaker_observations(session_id,segment_id,speaker_cluster,raw_speaker,embedding,model,audio_quality,source_kind,source_node,duration_seconds,created_at,learning_generation)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (e["session_id"],e["segment_id"],cluster,raw,e["embedding"],e["model"],e["audio_quality"],e["source_kind"],e["source_node"],e["duration_seconds"],now_iso(),int(e["learning_generation"] or 0)),
                ); converted += 1
            cur=con.execute(
                "UPDATE segments SET speaker_profile_id=NULL,speaker_confidence=NULL,speaker_match_method='legacy-profile-pruned' WHERE speaker_profile_id=?",
                (pid,),
            ); detached += int(cur.rowcount)
            con.execute("DELETE FROM speaker_profiles WHERE id=?",(pid,))
    return {"dry_run":False,"profile_ids":ids,"deleted_profiles":len(ids),"detached_segments":detached,"converted_observations":converted}


def accept_rematch_suggestion(path: Path, session_id: int, suggestion_id: int) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        row=con.execute("SELECT * FROM speaker_rematch_suggestions WHERE id=? AND session_id=?",(suggestion_id,session_id)).fetchone()
        if not row: raise KeyError("speaker_rematch_suggestion")
        if row["status"] == "accepted":
            return {"suggestion_id":suggestion_id,"status":"accepted","idempotent":True,"speaker_cluster":row["speaker_cluster"],"speaker_profile_id":row["candidate_profile_id"]}
        if row["status"] not in {"proposed","stale"}: raise ValueError("speaker_rematch_suggestion_conflict")
        cluster=str(row["speaker_cluster"]); profile_id=int(row["candidate_profile_id"])
    from .api_domain import assign_session_speaker_profile
    assigned=assign_session_speaker_profile(path,session_id,cluster,profile_id=profile_id)
    with connection(path) as con:
        con.execute("UPDATE speaker_rematch_suggestions SET status=CASE WHEN id=? THEN 'accepted' ELSE 'stale' END WHERE session_id=? AND speaker_cluster=? AND status IN ('proposed','stale')",(suggestion_id,session_id,cluster))
    return {"suggestion_id":suggestion_id,"status":"accepted","idempotent":False,"assignment":assigned}


def reject_rematch_suggestion(path: Path, session_id: int, suggestion_id: int) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        row=con.execute("SELECT * FROM speaker_rematch_suggestions WHERE id=? AND session_id=?",(suggestion_id,session_id)).fetchone()
        if not row: raise KeyError("speaker_rematch_suggestion")
        cluster=str(row["speaker_cluster"]); profile_id=int(row["candidate_profile_id"])
        if row["status"] == "rejected":
            return {"suggestion_id":suggestion_id,"status":"rejected","idempotent":True,"speaker_cluster":cluster,"speaker_profile_id":profile_id}
        if row["status"] == "accepted": raise ValueError("speaker_rematch_suggestion_conflict")
        now=now_iso()
        con.execute(
            """INSERT INTO speaker_match_rejections(session_id,speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(session_id,speaker_cluster,speaker_profile_id) DO UPDATE SET reason=excluded.reason,source_method=excluded.source_method,updated_at=excluded.updated_at""",
            (session_id,cluster,profile_id,"user-rejected-rematch","iterative-rematch",now,now),
        )
        con.execute("UPDATE speaker_rematch_suggestions SET status='rejected' WHERE id=?",(suggestion_id,))
    return {"suggestion_id":suggestion_id,"status":"rejected","idempotent":False,"speaker_cluster":cluster,"speaker_profile_id":profile_id}
