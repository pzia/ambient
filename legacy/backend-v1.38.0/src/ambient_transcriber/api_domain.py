from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .storage import (
    connection, read_connection,
    create_speaker_profile, promote_speaker_observations,
    get_session,
    get_speaker_profile,
    ensure_database_ready,
    rename_session,
    rename_speaker_profile,
    speaker_clusters,
    add_session_event,
)
from .util import now_iso
from .pagination import decode_cursor, encode_cursor


def _decode_json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except Exception:
        return fallback


def query_sessions(
    path: Path,
    *,
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    origin: str | None = None,
    started_from: str | None = None,
    started_to: str | None = None,
) -> dict[str, Any]:
    ensure_database_ready(path)
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("s.status=?"); params.append(status)
    if origin:
        where.append("s.origin=?"); params.append(origin)
    if started_from:
        where.append("s.started_at>=?"); params.append(started_from)
    if started_to:
        where.append("s.started_at<?"); params.append(started_to)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with read_connection(path) as con:
        total = int(con.execute(f"SELECT count(*) FROM sessions s{clause}", params).fetchone()[0])
        # Paginer les sessions AVANT la jointure segments. Sur un historique long,
        # l'ancienne requête agrégeait toute la table segments avant LIMIT/OFFSET.
        rows = con.execute(
            f"""WITH page AS (
                    SELECT s.* FROM sessions s{clause}
                    ORDER BY s.started_at DESC LIMIT ? OFFSET ?
                )
                SELECT p.*, count(seg.id) AS segment_count,
                       COALESCE(sum(CASE WHEN seg.is_duplicate=0 THEN 1 ELSE 0 END),0) AS visible_segment_count,
                       count(DISTINCT CASE WHEN seg.speaker_profile_id IS NOT NULL THEN seg.speaker_profile_id END) AS speaker_profile_count
                FROM page p LEFT JOIN segments seg ON seg.session_id=p.id
                GROUP BY p.id ORDER BY p.started_at DESC""",
            [*params, limit, offset],
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["source_metadata"] = _decode_json(item.pop("source_metadata_json", "{}"), {})
        items.append(item)
    return {"items": items, "page": {"limit": limit, "offset": offset, "total": total}}


def session_detail(path: Path, session_id: int) -> dict[str, Any] | None:
    item = get_session(path, session_id)
    if not item:
        return None
    result = {k: v for k, v in item.items() if k not in {"segments", "events", "speaker_aliases", "speaker_clusters"}}
    result["source_metadata"] = _decode_json(result.pop("source_metadata_json", "{}"), {})
    result["segment_count"] = len(item.get("segments", []))
    result["visible_segment_count"] = sum(1 for x in item.get("segments", []) if not x.get("is_duplicate") and not x.get("is_superseded"))
    result["speaker_count"] = len({x.get("speaker_profile_id") or x.get("speaker_cluster") for x in item.get("segments", []) if x.get("speaker_profile_id") or x.get("speaker_cluster")})
    return result


def _display_text(segment: dict[str, Any]) -> str:
    return str(segment.get("refined_text") or segment.get("final_text") or segment.get("raw_text") or "")


def _segment_payload(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(s["id"]),
        "started_at_ms": int(s["started_at_ms"]),
        "ended_at_ms": int(s["ended_at_ms"]),
        "text": _display_text(s),
        "raw_text": s.get("raw_text"),
        "final_text": s.get("final_text"),
        "refined_text": s.get("refined_text"),
        "source_kind": s.get("source_kind"),
        "source_node": s.get("source_node"),
        "speaker_raw": s.get("session_speaker"),
        "speaker_cluster": s.get("speaker_cluster"),
        "speaker_profile_id": s.get("speaker_profile_id"),
        "speaker_display": s.get("speaker_display"),
        "speaker_confidence": s.get("speaker_confidence"),
        "speaker_match_method": s.get("speaker_match_method"),
        "stt_engine": s.get("stt_engine"),
        "is_duplicate": bool(s.get("is_duplicate")),
        "duplicate_of_segment_id": s.get("duplicate_of_segment_id"),
        "revision": int(s.get("revision") or 0),
        "parent_segment_id": s.get("parent_segment_id"),
        "split_index": s.get("split_index"),
        "split_operation_id": s.get("split_operation_id"),
        "timing_approximate": bool(s.get("timing_approximate")),
        "reprocess_job_id": s.get("reprocess_job_id"),
        "source_audio_archive_id": s.get("source_audio_archive_id"),
        "structure_source_session_id": s.get("structure_source_session_id"),
        "structure_source_session_speaker": s.get("structure_source_session_speaker"),
    }


def _transcript_row_query(
    con: Any,
    session_id: int,
    *,
    include_duplicates: bool,
    after_started_at_ms: int | None = None,
    after_id: int | None = None,
    limit: int | None = None,
):
    where = ["seg.session_id=?", "COALESCE(seg.is_superseded,0)=0"]
    params: list[Any] = [int(session_id)]
    if not include_duplicates:
        where.append("COALESCE(seg.is_duplicate,0)=0")
    if after_started_at_ms is not None and after_id is not None:
        where.append("(seg.started_at_ms>? OR (seg.started_at_ms=? AND seg.id>?))")
        params.extend([int(after_started_at_ms), int(after_started_at_ms), int(after_id)])
    sql = f"""SELECT seg.*,
               CASE
                 WHEN p.id IS NOT NULL AND p.display_name IS NOT NULL AND trim(p.display_name)<>'' THEN p.display_name
                 WHEN p.id IS NOT NULL THEN 'Unknown-' || p.id
                 WHEN ac.display_name IS NOT NULL AND trim(ac.display_name)<>'' THEN ac.display_name
                 WHEN ar.display_name IS NOT NULL AND trim(ar.display_name)<>'' THEN ar.display_name
                 WHEN seg.speaker_cluster IS NOT NULL AND seg.speaker_cluster<>'' THEN seg.speaker_cluster
                 ELSE seg.session_speaker
               END AS speaker_display
          FROM segments seg
          LEFT JOIN speaker_profiles p ON p.id=seg.speaker_profile_id
          LEFT JOIN session_speaker_aliases ac
                 ON ac.session_id=seg.session_id AND ac.session_speaker=seg.speaker_cluster
          LEFT JOIN session_speaker_aliases ar
                 ON ar.session_id=seg.session_id AND ar.session_speaker=seg.session_speaker
         WHERE {' AND '.join(where)}
         ORDER BY seg.started_at_ms ASC,seg.id ASC"""
    if limit is not None:
        sql += " LIMIT ?"
        params.append(max(1, int(limit)))
    return con.execute(sql, params)


def _cursor_position(
    cursor: str | None,
    *,
    session_id: int,
    view: str,
    include_duplicates: bool,
    max_gap_ms: int,
) -> tuple[int | None, int | None]:
    if not cursor:
        return None, None
    payload = decode_cursor(cursor)
    expected = {
        "v": 1,
        "session_id": int(session_id),
        "view": str(view),
        "include_duplicates": bool(include_duplicates),
        "max_gap_ms": int(max_gap_ms) if view == "utterances" else None,
    }
    for key, value in expected.items():
        if payload.get(key) != value:
            raise ValueError("invalid_transcript_cursor")
    try:
        return int(payload["started_at_ms"]), int(payload["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid_transcript_cursor") from exc


def _next_transcript_cursor(
    *,
    session_id: int,
    view: str,
    include_duplicates: bool,
    max_gap_ms: int,
    started_at_ms: int,
    segment_id: int,
) -> str:
    return encode_cursor({
        "v": 1,
        "session_id": int(session_id),
        "view": str(view),
        "include_duplicates": bool(include_duplicates),
        "max_gap_ms": int(max_gap_ms) if view == "utterances" else None,
        "started_at_ms": int(started_at_ms),
        "id": int(segment_id),
    })


def paginated_transcript(
    path: Path,
    session_id: int,
    *,
    view: str,
    limit: int = 200,
    cursor: str | None = None,
    include_duplicates: bool = False,
    max_gap_ms: int = 1600,
) -> dict[str, Any] | None:
    """Return one transcript page without materializing the full session.

    `view=segments` reads at most limit+1 source rows. `view=utterances` streams
    source rows until the requested number of complete logical utterances and the
    minimal look-ahead needed to establish the last page boundary are known.
    """
    ensure_database_ready(path)
    page_limit = max(1, min(500, int(limit)))
    after_ms, after_id = _cursor_position(
        cursor,
        session_id=session_id,
        view=view,
        include_duplicates=include_duplicates,
        max_gap_ms=max_gap_ms,
    )
    with read_connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?", (int(session_id),)).fetchone():
            return None

        if view == "segments":
            rows = list(_transcript_row_query(
                con,
                session_id,
                include_duplicates=include_duplicates,
                after_started_at_ms=after_ms,
                after_id=after_id,
                limit=page_limit + 1,
            ))
            has_more = len(rows) > page_limit
            selected = rows[:page_limit]
            items = [_segment_payload(dict(row)) for row in selected]
            next_cursor = None
            if has_more and selected:
                last = selected[-1]
                next_cursor = _next_transcript_cursor(
                    session_id=session_id,
                    view=view,
                    include_duplicates=include_duplicates,
                    max_gap_ms=max_gap_ms,
                    started_at_ms=int(last["started_at_ms"]),
                    segment_id=int(last["id"]),
                )
            return {
                "session_id": int(session_id),
                "view": view,
                "items": items,
                "page": {"limit": page_limit, "next_cursor": next_cursor, "has_more": has_more},
            }

        if view != "utterances":
            raise ValueError("invalid_view")

        utterances: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        current_last_pos: tuple[int, int] | None = None
        has_more = False
        next_cursor = None

        rows = _transcript_row_query(
            con,
            session_id,
            include_duplicates=include_duplicates,
            after_started_at_ms=after_ms,
            after_id=after_id,
        )
        for raw in rows:
            seg = _segment_payload(dict(raw))
            text = str(seg.get("text") or "").strip()
            if not text:
                continue
            speaker_key = seg.get("speaker_profile_id") or seg.get("speaker_cluster") or seg.get("speaker_raw")
            compatible = bool(
                current
                and current["speaker_key"] == speaker_key
                and current["source_kind"] == seg.get("source_kind")
                and int(seg["started_at_ms"]) - int(current["ended_at_ms"]) <= int(max_gap_ms)
            )
            if compatible:
                current["ended_at_ms"] = seg["ended_at_ms"]
                current["segment_ids"].append(seg["id"])
                current["text"] = (current["text"].rstrip() + " " + text).strip()
                current["speaker_confidence"] = min(
                    [x for x in (current.get("speaker_confidence"), seg.get("speaker_confidence")) if x is not None],
                    default=None,
                )
                current_last_pos = (int(seg["started_at_ms"]), int(seg["id"]))
                continue

            if current is not None:
                utterances.append(current)
                if len(utterances) >= page_limit:
                    has_more = True
                    assert current_last_pos is not None
                    next_cursor = _next_transcript_cursor(
                        session_id=session_id,
                        view=view,
                        include_duplicates=include_duplicates,
                        max_gap_ms=max_gap_ms,
                        started_at_ms=current_last_pos[0],
                        segment_id=current_last_pos[1],
                    )
                    current = None
                    break

            current = {
                "id": f"u-{seg['id']}",
                "started_at_ms": seg["started_at_ms"],
                "ended_at_ms": seg["ended_at_ms"],
                "segment_ids": [seg["id"]],
                "text": text,
                "speaker_key": speaker_key,
                "speaker_profile_id": seg.get("speaker_profile_id"),
                "speaker_cluster": seg.get("speaker_cluster"),
                "speaker_display": seg.get("speaker_display"),
                "speaker_confidence": seg.get("speaker_confidence"),
                "source_kind": seg.get("source_kind"),
                "source_node": seg.get("source_node"),
            }
            current_last_pos = (int(seg["started_at_ms"]), int(seg["id"]))

        if current is not None and len(utterances) < page_limit:
            utterances.append(current)

        return {
            "session_id": int(session_id),
            "view": view,
            "items": utterances,
            "page": {"limit": page_limit, "next_cursor": next_cursor, "has_more": has_more},
        }


def transcript_segments(path: Path, session_id: int, *, include_duplicates: bool = False) -> list[dict[str, Any]] | None:
    session = get_session(path, session_id)
    if not session:
        return None
    out: list[dict[str, Any]] = []
    for s in session.get("segments", []):
        if s.get("is_superseded"):
            continue
        if not include_duplicates and s.get("is_duplicate"):
            continue
        out.append(_segment_payload(s))
    return out


def consolidated_utterances(path: Path, session_id: int, *, max_gap_ms: int = 1600) -> list[dict[str, Any]] | None:
    segments = transcript_segments(path, session_id, include_duplicates=False)
    if segments is None:
        return None
    utterances: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        speaker_key = seg.get("speaker_profile_id") or seg.get("speaker_cluster") or seg.get("speaker_raw")
        compatible = bool(
            current
            and current["speaker_key"] == speaker_key
            and current["source_kind"] == seg.get("source_kind")
            and int(seg["started_at_ms"]) - int(current["ended_at_ms"]) <= max_gap_ms
        )
        if compatible:
            current["ended_at_ms"] = seg["ended_at_ms"]
            current["segment_ids"].append(seg["id"])
            current["text"] = (current["text"].rstrip() + " " + text).strip()
            current["speaker_confidence"] = min(
                [x for x in (current.get("speaker_confidence"), seg.get("speaker_confidence")) if x is not None],
                default=None,
            )
        else:
            if current:
                utterances.append(current)
            current = {
                "id": f"u-{seg['id']}",
                "started_at_ms": seg["started_at_ms"],
                "ended_at_ms": seg["ended_at_ms"],
                "segment_ids": [seg["id"]],
                "text": text,
                "speaker_key": speaker_key,
                "speaker_profile_id": seg.get("speaker_profile_id"),
                "speaker_cluster": seg.get("speaker_cluster"),
                "speaker_display": seg.get("speaker_display"),
                "speaker_confidence": seg.get("speaker_confidence"),
                "source_kind": seg.get("source_kind"),
                "source_node": seg.get("source_node"),
            }
    if current:
        utterances.append(current)
    return utterances


def session_speakers(path: Path, session_id: int) -> list[dict[str, Any]] | None:
    session = get_session(path, session_id)
    if not session:
        return None
    clusters = {str(x.get("label")): dict(x) for x in speaker_clusters(path, session_id)}
    with connection(path) as con:
        rejection_rows = con.execute(
            "SELECT speaker_cluster,speaker_profile_id FROM speaker_match_rejections WHERE session_id=? ORDER BY speaker_profile_id",
            (session_id,),
        ).fetchall()
    rejections: dict[str, list[int]] = {}
    for rejection in rejection_rows:
        rejections.setdefault(str(rejection[0]), []).append(int(rejection[1]))
    aggregate: dict[str, dict[str, Any]] = {}
    for seg in session.get("segments", []):
        if seg.get("is_duplicate") or seg.get("is_superseded"):
            continue
        cluster = str(seg.get("speaker_cluster") or seg.get("session_speaker") or "unknown")
        row = aggregate.setdefault(cluster, {
            "speaker_cluster": cluster,
            "display_name": seg.get("speaker_display") or cluster,
            "speaker_profile_id": seg.get("speaker_profile_id"),
            "segment_count": 0,
            "duration_ms": 0,
            "sample_segment_ids": [],
            "raw_labels": set(),
            "match_methods": set(),
        })
        row["segment_count"] += 1
        row["duration_ms"] += max(0, int(seg.get("ended_at_ms") or 0) - int(seg.get("started_at_ms") or 0))
        if len(row["sample_segment_ids"]) < 5:
            row["sample_segment_ids"].append(int(seg["id"]))
        if seg.get("session_speaker"):
            row["raw_labels"].add(str(seg["session_speaker"]))
        if seg.get("speaker_match_method"):
            row["match_methods"].add(str(seg["speaker_match_method"]))
        if row["speaker_profile_id"] is None and seg.get("speaker_profile_id") is not None:
            row["speaker_profile_id"] = seg.get("speaker_profile_id")
    out = []
    for key, row in aggregate.items():
        cluster_info = clusters.get(key, {})
        row["raw_labels"] = sorted(row["raw_labels"])
        row["match_methods"] = sorted(row["match_methods"])
        row["cluster_confidence"] = cluster_info.get("min_confidence")
        row["rejected_profile_ids"] = rejections.get(key, [])
        out.append(row)
    return sorted(out, key=lambda x: (x["speaker_cluster"] == "unknown", x["speaker_cluster"]))


def speaker_profiles(path: Path, *, limit: int = 100, offset: int = 0, status: str | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    where = " WHERE p.status=?" if status else " WHERE p.status!='reset'"
    params: list[Any] = [status] if status else []
    with read_connection(path) as con:
        total = int(con.execute(f"SELECT count(*) FROM speaker_profiles p{where}", params).fetchone()[0])
        rows = con.execute(
            f"""SELECT p.*,count(e.id) AS embedding_count,max(e.created_at) AS last_embedding_at,
                       count(DISTINCT e.session_id) AS session_count
                FROM speaker_profiles p LEFT JOIN speaker_embeddings e ON e.speaker_profile_id=p.id
                {where} GROUP BY p.id ORDER BY COALESCE(p.display_name,''),p.id LIMIT ? OFFSET ?""",
            [*params, limit, offset],
        ).fetchall()
    return {"items": [dict(x) for x in rows], "page": {"limit": limit, "offset": offset, "total": total}}


def speaker_profile_detail(path: Path, profile_id: int) -> dict[str, Any] | None:
    item = get_speaker_profile(path, profile_id)
    if not item:
        return None
    with connection(path) as con:
        rows = con.execute(
            """SELECT DISTINCT s.id,s.title,s.started_at,s.ended_at,s.origin
               FROM segments seg JOIN sessions s ON s.id=seg.session_id
               WHERE seg.speaker_profile_id=? ORDER BY s.started_at DESC LIMIT 100""",
            (profile_id,),
        ).fetchall()
    item["sessions"] = [dict(x) for x in rows]
    return item



def speaker_profile_assignments(path: Path, profile_id: int, *, limit: int = 100, offset: int = 0) -> dict[str, Any] | None:
    ensure_database_ready(path)
    if not get_speaker_profile(path,profile_id): return None
    with read_connection(path) as con:
        total=int(con.execute("""SELECT count(*) FROM (SELECT seg.session_id,COALESCE(seg.speaker_cluster,seg.session_speaker,'unknown') cluster
                     FROM segments seg WHERE seg.speaker_profile_id=? AND COALESCE(seg.is_duplicate,0)=0 AND COALESCE(seg.is_superseded,0)=0
                     GROUP BY seg.session_id,cluster)""",(profile_id,)).fetchone()[0])
        rows=con.execute("""SELECT seg.session_id,s.title AS session_title,s.started_at AS session_started_at,s.ended_at AS session_ended_at,
                     COALESCE(seg.speaker_cluster,seg.session_speaker,'unknown') AS speaker_cluster,
                     count(*) AS segment_count,
                     sum(max(0,seg.ended_at_ms-seg.started_at_ms)) AS duration_ms,
                     min(seg.speaker_confidence) AS min_confidence,max(seg.speaker_confidence) AS max_confidence,
                     group_concat(DISTINCT COALESCE(seg.speaker_match_method,'')) AS methods
              FROM segments seg JOIN sessions s ON s.id=seg.session_id
              WHERE seg.speaker_profile_id=? AND COALESCE(seg.is_duplicate,0)=0 AND COALESCE(seg.is_superseded,0)=0
              GROUP BY seg.session_id,speaker_cluster ORDER BY s.started_at DESC LIMIT ? OFFSET ?""",(profile_id,limit,offset)).fetchall()
        items=[]
        for row in rows:
            item=dict(row); cluster=str(item["speaker_cluster"]); sid=int(item["session_id"])
            methods=sorted(x for x in str(item.pop("methods") or "").split(",") if x)
            samples=con.execute("SELECT id,audio_path FROM speaker_audio_samples WHERE session_id=? AND speaker_cluster=? ORDER BY id DESC LIMIT 3",(sid,cluster)).fetchall()
            preview_ids=[int(x[0]) for x in samples if Path(str(x[1] or "")).is_file()]
            rejects=con.execute("SELECT speaker_profile_id,reason,source_method,updated_at FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=? ORDER BY speaker_profile_id",(sid,cluster)).fetchall()
            human=any(m.startswith("user-") or m.startswith("manual-") for m in methods)
            item.update({"methods":methods,"provenance":"human" if human else "automatic","preview_available":bool(preview_ids),"sample_ids":preview_ids,"constraints":[dict(x) for x in rejects]})
            items.append(item)
    return {"speaker_profile_id":profile_id,"items":items,"page":{"limit":limit,"offset":offset,"total":total}}

def speaker_samples(path: Path, profile_id: int, *, limit: int = 20, offset:int=0, with_page:bool=False) -> list[dict[str, Any]] | dict[str, Any] | None:
    ensure_database_ready(path)
    if not get_speaker_profile(path, profile_id):
        return None
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    with read_connection(path) as con:
        total=int(con.execute("SELECT count(*) FROM segments WHERE speaker_profile_id=? AND is_duplicate=0",(profile_id,)).fetchone()[0]) if with_page else 0
        rows = con.execute(
            """SELECT seg.id,seg.session_id,seg.started_at_ms,seg.ended_at_ms,seg.source_kind,seg.source_node,
                      COALESCE(seg.refined_text,seg.final_text,seg.raw_text,'') AS text,
                      seg.speaker_confidence,seg.speaker_match_method,s.started_at AS session_started_at,s.title AS session_title
               FROM segments seg JOIN sessions s ON s.id=seg.session_id
               WHERE seg.speaker_profile_id=? AND seg.is_duplicate=0
               ORDER BY seg.id DESC LIMIT ? OFFSET ?""",
            (profile_id,page_limit,page_offset),
        ).fetchall()
    items=[dict(x) for x in rows]
    if with_page:return {"speaker_profile_id":profile_id,"items":items,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return items

def assign_session_speaker_profile(
    path: Path,
    session_id: int,
    speaker_cluster: str,
    *,
    profile_id: int | None = None,
    display_name: str | None = None,
) -> dict[str, Any]:
    ensure_database_ready(path)
    if not get_session(path, session_id):
        raise KeyError("session")
    if profile_id is None:
        profile_id = create_speaker_profile(path, display_name=display_name, status="confirmed" if display_name else "unknown")
    elif not get_speaker_profile(path, profile_id):
        raise KeyError("profile")
    if display_name:
        rename_speaker_profile(path, profile_id, display_name)
    with connection(path) as con:
        # V1.25: speaker_cluster is segment-authoritative. A raw provider label may
        # legitimately occur in several acoustic clusters, so never expand a
        # cluster correction through session_speaker_members when direct Sx rows exist.
        selected = con.execute(
            "SELECT id,speaker_profile_id FROM segments WHERE session_id=? AND speaker_cluster=?",
            (session_id, speaker_cluster),
        ).fetchall()
        if not selected:
            # Backward compatibility for pre-clustering/legacy rows.
            selected = con.execute(
                "SELECT id,speaker_profile_id FROM segments WHERE session_id=? AND session_speaker=? AND speaker_cluster IS NULL",
                (session_id, speaker_cluster),
            ).fetchall()
        if not selected:
            raise KeyError("speaker_cluster")
        segment_ids = [int(r[0]) for r in selected]
        old_profile_ids = {int(r[1]) for r in selected if r[1] is not None and int(r[1]) != int(profile_id)}
        placeholders = ",".join("?" for _ in segment_ids)
        cur = con.execute(
            f"UPDATE segments SET speaker_profile_id=?,speaker_confidence=1.0,speaker_match_method='user-confirmed' WHERE id IN ({placeholders})",
            [profile_id, *segment_ids],
        )
        # Human confirmation also re-homes the acoustic references extracted from
        # these exact segments. Future cross-session matching therefore learns
        # from the correction instead of merely changing the UI label.
        con.execute(
            f"UPDATE speaker_embeddings SET speaker_profile_id=?,matching_eligible=1 WHERE segment_id IN ({placeholders})",
            [profile_id, *segment_ids],
        )
        # Une confirmation humaine explicite est autoritaire : si ce profil avait
        # précédemment été rejeté pour ce speaker de session, on lève uniquement
        # cette contrainte négative. Les autres rejets restent actifs.
        con.execute(
            "DELETE FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id=?",
            (session_id, speaker_cluster, profile_id),
        )
        con.execute("UPDATE speaker_profiles SET status='confirmed',updated_at=? WHERE id=?", (now_iso(), profile_id))
        # Promote session-local unresolved acoustic observations only after human confirmation.
        # This avoids creating global unknown profiles while still learning from validated identities.
        # Remove only truly orphaned auto-created unknown profiles. Confirmed or
        # named profiles are never deleted implicitly.
        for old_id in old_profile_ids:
            orphan = con.execute(
                """SELECT p.status,p.display_name,
                          (SELECT count(*) FROM segments WHERE speaker_profile_id=p.id),
                          (SELECT count(*) FROM speaker_embeddings WHERE speaker_profile_id=p.id)
                   FROM speaker_profiles p WHERE p.id=?""",
                (old_id,),
            ).fetchone()
            if orphan and orphan[0] == "unknown" and not orphan[1] and int(orphan[2]) == 0 and int(orphan[3]) == 0:
                con.execute("DELETE FROM speaker_profiles WHERE id=?", (old_id,))
    promoted_observations = promote_speaker_observations(path, session_id=session_id, speaker_cluster=speaker_cluster, profile_id=int(profile_id))
    return {"session_id": session_id, "speaker_cluster": speaker_cluster, "speaker_profile_id": profile_id, "updated_segments": cur.rowcount, "promoted_observations": promoted_observations}


def unassign_session_speaker_profile(path: Path, session_id: int, speaker_cluster: str) -> dict[str, Any]:
    """Retire une identité globale sans supprimer le profil et mémorise le rejet humain.

    La contrainte négative est limitée au speaker de cette session. Elle empêche
    le matcher acoustique de reproposer automatiquement le même profil pour Sx,
    y compris lorsque de nouveaux labels bruts chunk_N:SPEAKER_YY sont ensuite
    réconciliés dans ce cluster.
    """
    ensure_database_ready(path)
    if not get_session(path, session_id):
        raise KeyError("session")
    with connection(path) as con:
        selected = con.execute(
            "SELECT id,speaker_profile_id,speaker_match_method FROM segments WHERE session_id=? AND speaker_cluster=?",
            (session_id, speaker_cluster),
        ).fetchall()
        if not selected:
            selected = con.execute(
                "SELECT id,speaker_profile_id,speaker_match_method FROM segments WHERE session_id=? AND session_speaker=? AND speaker_cluster IS NULL",
                (session_id, speaker_cluster),
            ).fetchall()
        if not selected:
            raise KeyError("speaker_cluster")

        segment_ids = [int(r[0]) for r in selected]
        attached_profile_ids = {int(r[1]) for r in selected if r[1] is not None}
        candidates_to_reject: set[int] = set()
        methods = {str(r[2]) for r in selected if r[2]}
        for row in selected:
            attached = int(row[1]) if row[1] is not None else None
            method = str(row[2] or "")
            if method.startswith("voiceprint-proposed:"):
                # Le profil attaché est ici un conteneur unknown interne ; la vraie
                # proposition à rejeter est encodée dans la méthode.
                try:
                    candidates_to_reject.add(int(method.split(":", 1)[1]))
                except (ValueError, IndexError):
                    pass
            elif method == "voiceprint-new":
                # Aucun profil global n'avait été proposé : désidentifier suffit.
                pass
            elif attached is not None:
                candidates_to_reject.add(attached)
        source_method = ",".join(sorted(methods)) or None
        now = now_iso()
        for rejected_profile_id in sorted(candidates_to_reject):
            # La suppression d'association ne supprime jamais le profil global.
            # Elle enregistre seulement une contrainte session-speaker -> profil.
            con.execute(
                """INSERT INTO speaker_match_rejections(
                       session_id,speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at
                   ) VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(session_id,speaker_cluster,speaker_profile_id) DO UPDATE SET
                       reason=excluded.reason,source_method=excluded.source_method,updated_at=excluded.updated_at""",
                (session_id, speaker_cluster, rejected_profile_id, "user-unidentified", source_method, now, now),
            )
            # Le profil lui-même n'est pas supprimé, mais ses références de matching
            # changent : updated_at sert aussi de signal SSE speakers.changed.
            con.execute("UPDATE speaker_profiles SET updated_at=? WHERE id=?", (now, rejected_profile_id))

        changed_segments = sum(
            1 for row in selected
            if row[1] is not None or row[2] != "user-unidentified"
        )
        placeholders = ",".join("?" for _ in segment_ids)
        con.execute(
            f"UPDATE segments SET speaker_profile_id=NULL,speaker_confidence=NULL,speaker_match_method='user-unidentified' WHERE id IN ({placeholders})",
            segment_ids,
        )
        # Les références acoustiques sont conservées pour audit/réaffectation,
        # mais elles ne doivent plus entraîner ni scorer l'ancien profil.
        emb_cur = con.execute(
            f"UPDATE speaker_embeddings SET matching_eligible=0 WHERE segment_id IN ({placeholders}) AND COALESCE(matching_eligible,1)<>0",
            segment_ids,
        )
        rejected_rows = con.execute(
            "SELECT speaker_profile_id FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=? ORDER BY speaker_profile_id",
            (session_id, speaker_cluster),
        ).fetchall()

    return {
        "session_id": session_id,
        "speaker_cluster": speaker_cluster,
        "previous_profile_ids": sorted(attached_profile_ids),
        "rejected_profile_ids": [int(r[0]) for r in rejected_rows],
        "updated_segments": changed_segments,
        "deactivated_embeddings": int(emb_cur.rowcount),
        "already_unidentified": changed_segments == 0,
    }

def unassign_profile_from_session(path: Path, session_id: int, profile_id: int) -> dict[str, Any]:
    """CCR-019: retire atomiquement un profil global de tous les clusters d'une session."""
    ensure_database_ready(path)
    if session_id <= 0:
        raise ValueError("invalid_session_id")
    if profile_id <= 0:
        raise ValueError("invalid_profile_id")
    if not get_session(path, session_id):
        raise KeyError("session")
    if not get_speaker_profile(path, profile_id):
        raise KeyError("speaker_profile")

    now = now_iso()
    with connection(path) as con:
        # Verrou writer précoce: aucune désidentification partielle ne peut devenir visible.
        con.execute("BEGIN IMMEDIATE")
        # Revalidation sous verrou: une mutation concurrente ne peut pas transformer
        # la décision utilisateur en succès partiel ou ambigu.
        if not con.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
            raise KeyError("session")
        if not con.execute("SELECT 1 FROM speaker_profiles WHERE id=?", (profile_id,)).fetchone():
            raise KeyError("speaker_profile")
        rows = con.execute(
            """SELECT id,COALESCE(speaker_cluster,session_speaker,'unknown') AS speaker_cluster,
                      speaker_match_method
               FROM segments
               WHERE session_id=? AND speaker_profile_id=?
                 AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0
               ORDER BY id""",
            (session_id, profile_id),
        ).fetchall()
        if not rows:
            prior = [str(r[0]) for r in con.execute(
                "SELECT DISTINCT speaker_cluster FROM speaker_match_rejections WHERE session_id=? AND speaker_profile_id=? ORDER BY speaker_cluster",
                (session_id, profile_id),
            ).fetchall()]
            return {
                "session_id": session_id, "speaker_profile_id": profile_id,
                "speaker_clusters": prior, "updated_segments": 0,
                "deactivated_embeddings": 0, "already_absent": True,
            }

        segment_ids = [int(r["id"]) for r in rows]
        clusters = sorted({str(r["speaker_cluster"]) for r in rows})
        methods_by_cluster: dict[str, set[str]] = {c: set() for c in clusters}
        for row in rows:
            method = str(row["speaker_match_method"] or "").strip()
            if method:
                methods_by_cluster[str(row["speaker_cluster"])].add(method)

        for cluster in clusters:
            source_method = ",".join(sorted(methods_by_cluster.get(cluster, set()))) or None
            con.execute(
                """INSERT INTO speaker_match_rejections(
                       session_id,speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at
                   ) VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(session_id,speaker_cluster,speaker_profile_id) DO UPDATE SET
                     reason=excluded.reason,source_method=excluded.source_method,updated_at=excluded.updated_at""",
                (session_id, cluster, profile_id, "user-profile-absent-from-session", source_method, now, now),
            )

        placeholders = ",".join("?" for _ in segment_ids)
        cur = con.execute(
            f"UPDATE segments SET speaker_profile_id=NULL,speaker_confidence=NULL,speaker_match_method='user-profile-absent' WHERE id IN ({placeholders}) AND speaker_profile_id=?",
            [*segment_ids, profile_id],
        )
        if int(cur.rowcount) != len(segment_ids):
            raise RuntimeError("session_speaker_assignment_conflict")
        # Le profil est déclaré absent de toute la session : toute référence vocale
        # issue de cette session et rattachée à ce profil devient inéligible, même
        # si un ancien embedding n'a plus de segment_id exploitable.
        emb_cur = con.execute(
            "UPDATE speaker_embeddings SET matching_eligible=0 WHERE session_id=? AND speaker_profile_id=? AND COALESCE(matching_eligible,1)<>0",
            (session_id, profile_id),
        )
        con.execute("UPDATE speaker_profiles SET updated_at=? WHERE id=?", (now, profile_id))
        detail = json.dumps({
            "reason": "speaker-profile-unidentified",
            "speaker_profile_id": profile_id,
            "speaker_clusters": clusters,
        }, ensure_ascii=False)
        # Les invalidations font partie de la même transaction métier que la
        # désidentification : succès complet ou rollback complet.
        con.execute(
            "INSERT INTO session_events(session_id,stream_id,event_type,occurred_at,detail_json) VALUES (?,NULL,'transcript_changed',?,?)",
            (session_id, now, detail),
        )
        con.execute(
            "INSERT INTO session_events(session_id,stream_id,event_type,occurred_at,detail_json) VALUES (?,NULL,'speakers_changed',?,?)",
            (session_id, now, detail),
        )

    return {
        "session_id": session_id, "speaker_profile_id": profile_id,
        "speaker_clusters": clusters, "updated_segments": len(segment_ids),
        "deactivated_embeddings": int(emb_cur.rowcount), "already_absent": False,
    }


def rename_session_api(path: Path, session_id: int, title: str) -> dict[str, Any]:
    if not get_session(path, session_id):
        raise KeyError("session")
    rename_session(path, session_id, title)
    return session_detail(path, session_id) or {}


def rename_speaker_api(path: Path, profile_id: int, display_name: str) -> dict[str, Any]:
    if not get_speaker_profile(path, profile_id):
        raise KeyError("profile")
    rename_speaker_profile(path, profile_id, display_name)
    return speaker_profile_detail(path, profile_id) or {}


def event_cursor(path: Path) -> dict[str, Any]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        segment_id = int(con.execute("SELECT COALESCE(max(id),0) FROM segments").fetchone()[0])
        session_id = int(con.execute("SELECT COALESCE(max(id),0) FROM sessions").fetchone()[0])
        profile_row = con.execute("SELECT COALESCE(max(updated_at),'') FROM speaker_profiles").fetchone()
        transcript_change_id=int(con.execute("SELECT COALESCE(max(id),0) FROM session_events WHERE event_type='transcript_changed'").fetchone()[0])
        speakers_change_id=int(con.execute("SELECT COALESCE(max(id),0) FROM session_events WHERE event_type='speakers_changed'").fetchone()[0])
    return {"segment_id": segment_id, "session_id": session_id, "speaker_updated_at": str(profile_row[0] or ""),
            "transcript_change_id":transcript_change_id,"speakers_change_id":speakers_change_id}


def session_speaker_preview_samples(path: Path, session_id: int, speaker_cluster: str) -> list[dict[str, Any]]:
    from .storage import session_speaker_audio_samples
    ensure_database_ready(path)
    if not get_session(path, session_id):
        raise KeyError("session")
    # A cluster can exist even if it currently has no retained audio sample.
    clusters = session_speakers(path, session_id)
    if not any(str(item.get("speaker_cluster")) == speaker_cluster for item in clusters):
        raise KeyError("speaker_cluster")
    return session_speaker_audio_samples(path, session_id, speaker_cluster)
