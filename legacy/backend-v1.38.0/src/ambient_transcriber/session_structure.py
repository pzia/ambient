from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .media import clip_wav_ms
from .storage import connection, ensure_database_ready, read_connection, cancel_pending_batches_for_sessions_con
from .util import now_iso


@dataclass(slots=True)
class SessionStructureError(RuntimeError):
    code: str
    message: str
    status: int = 409
    details: Any = None

    def __str__(self) -> str:
        return self.message


def _dt(value: Any) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("missing_timestamp")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def _iso_add_ms(value: str, delta_ms: int) -> str:
    return (_dt(value) + timedelta(milliseconds=int(delta_ms))).isoformat()


def _duration_ms(session: dict[str, Any]) -> int:
    started = _dt(session["started_at"])
    ended_raw = session.get("ended_at")
    if ended_raw:
        return max(0, round((_dt(ended_raw) - started).total_seconds() * 1000))
    return 0


def _structure_blockers_con(con, session_id: int, *, allow_pending_batch: bool = False) -> list[dict[str, Any]]:
    checks = [
        ("processing_jobs", "state IN ('pending','running')"),
        ("audio_reprocess_jobs", "state IN ('pending','running','cancelling')"),
        ("stt_comparison_jobs", "state IN ('pending','running')"),
        ("batch_transcriptions", "state IN ('running','cancelling')" if allow_pending_batch else "state IN ('pending','running','cancelling')"),
    ]
    blockers: list[dict[str, Any]] = []
    for table, clause in checks:
        rows = con.execute(
            f"SELECT id,state FROM {table} WHERE session_id=? AND {clause} ORDER BY id",
            (session_id,),
        ).fetchall()
        for row in rows:
            blockers.append({"kind": table, "id": row["id"], "state": str(row["state"])})
    return blockers


def _structure_busy_con(con, session_id: int, *, allow_pending_batch: bool = False) -> bool:
    return bool(_structure_blockers_con(con, session_id, allow_pending_batch=allow_pending_batch))


def _load_session_con(con, session_id: int) -> dict[str, Any]:
    row = con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    if not row:
        raise SessionStructureError("session_not_found", "Session introuvable", 404)
    return dict(row)


def _ensure_editable_con(con, session: dict[str, Any], *, allow_pending_batch: bool = False) -> None:
    if str(session.get("status") or "") != "closed":
        raise SessionStructureError("session_not_closed", "La session doit être fermée", 409)
    if session.get("superseded_by_operation_id"):
        raise SessionStructureError(
            "session_structure_changed",
            "La session source a déjà été remplacée par une opération structurelle",
            409,
            {"operation_id": session.get("superseded_by_operation_id")},
        )
    blockers = _structure_blockers_con(con, int(session["id"]), allow_pending_batch=allow_pending_batch)
    if blockers:
        raise SessionStructureError(
            "session_structure_busy", "Une opération incompatible est en cours sur la session", 409,
            {"session_id": int(session["id"]), "blockers": blockers},
        )


def _counts_con(con, session_id: int) -> dict[str, int]:
    return {
        "documents": int(con.execute("SELECT count(*) FROM session_documents WHERE session_id=?", (session_id,)).fetchone()[0]),
        "attachments": int(con.execute("SELECT count(*) FROM session_attachments WHERE session_id=?", (session_id,)).fetchone()[0]),
        "batch_transcriptions": int(con.execute("SELECT count(*) FROM batch_transcriptions WHERE session_id=?", (session_id,)).fetchone()[0]),
    }


def _archives_con(con, session_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM session_audio_archives WHERE session_id=? AND state!='deleted' ORDER BY started_at,id",
        (session_id,),
    ).fetchall()]


def _visible_segments_con(con, session_id: int) -> list[dict[str, Any]]:
    return [dict(r) for r in con.execute(
        """SELECT * FROM segments WHERE session_id=?
           AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0
           ORDER BY started_at_ms,id""",
        (session_id,),
    ).fetchall()]


def _archive_bounds(archive: dict[str, Any]) -> tuple[datetime, datetime]:
    start = _dt(archive["started_at"])
    if archive.get("ended_at"):
        end = _dt(archive["ended_at"])
    else:
        end = start + timedelta(milliseconds=max(0, int(archive.get("duration_ms") or 0)))
    return start, end


def _media_summary(archives: list[dict[str, Any]]) -> dict[str, Any]:
    available = []
    missing = []
    for archive in archives:
        path = Path(str(archive.get("audio_path") or ""))
        if path.is_file():
            available.append(int(archive["id"]))
        else:
            missing.append(int(archive["id"]))
    return {
        "archive_count": len(archives),
        "available_archive_count": len(available),
        "missing_archive_ids": missing,
        "audio_available": bool(available),
    }


def split_session_plan(path: Path, session_id: int, *, before_segment_id: int) -> dict[str, Any]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        session = _load_session_con(con, int(session_id))
        _ensure_editable_con(con, session)
        segments = _visible_segments_con(con, int(session_id))
        target = next((s for s in segments if int(s["id"]) == int(before_segment_id)), None)
        if not target:
            raise SessionStructureError("invalid_session_split_point", "Le segment de frontière n'appartient pas au transcript actif", 400)
        cut_at_ms = int(target["started_at_ms"])
        if cut_at_ms <= 0:
            raise SessionStructureError("invalid_session_split_point", "La frontière doit laisser du contenu de chaque côté", 400)
        crossing = [int(s["id"]) for s in segments if int(s["started_at_ms"]) < cut_at_ms < int(s["ended_at_ms"])]
        if crossing:
            raise SessionStructureError(
                "invalid_session_split_point",
                "La frontière coupe un segment actif; choisir une frontière temporelle non ambiguë",
                400,
                {"crossing_segment_ids": crossing},
            )
        left = [s for s in segments if int(s["started_at_ms"]) < cut_at_ms]
        right = [s for s in segments if int(s["started_at_ms"]) >= cut_at_ms]
        if not left or not right:
            raise SessionStructureError("invalid_session_split_point", "La frontière doit laisser du contenu de chaque côté", 400)
        archives = _archives_con(con, int(session_id))
        media = _media_summary(archives)
        counts = _counts_con(con, int(session_id))
        session_duration = _duration_ms(session)
        right_duration = max(0, session_duration - cut_at_ms)
        warnings = [f"audio_archive_missing:{x}" for x in media["missing_archive_ids"]]
        return {
            "operation": "split",
            "dry_run": True,
            "source_session_id": int(session_id),
            "before_segment_id": int(before_segment_id),
            "cut_at_ms": cut_at_ms,
            "left": {
                "segment_count": len(left),
                "duration_ms": cut_at_ms,
                "audio_available": media["audio_available"],
            },
            "right": {
                "segment_count": len(right),
                "duration_ms": right_duration,
                "audio_available": media["audio_available"],
            },
            "documents_preserved_on_source": counts["documents"],
            "attachments_preserved_on_source": counts["attachments"],
            "batch_transcriptions_preserved_on_source": counts["batch_transcriptions"],
            "new_batch_required": bool(media["audio_available"]),
            "audio": media,
            "warnings": warnings,
        }


def merge_sessions_plan(path: Path, session_ids: list[int], *, order: list[int] | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    ids = [int(x) for x in session_ids]
    if len(ids) != 2 or len(set(ids)) != 2:
        raise SessionStructureError("invalid_session_merge_order", "La version 1.20 accepte exactement deux sessions distinctes", 400)
    order_ids = [int(x) for x in (order or ids)]
    if len(order_ids) != 2 or set(order_ids) != set(ids):
        raise SessionStructureError("invalid_session_merge_order", "order doit contenir exactement les deux session_ids", 400)
    with read_connection(path) as con:
        sessions = {sid: _load_session_con(con, sid) for sid in ids}
        for session in sessions.values():
            _ensure_editable_con(con, session, allow_pending_batch=True)
        first, second = sessions[order_ids[0]], sessions[order_ids[1]]
        incompatibilities: list[str] = []
        if _dt(first["started_at"]) > _dt(second["started_at"]):
            incompatibilities.append("order_not_chronological")
        first_end = _dt(first["ended_at"]) if first.get("ended_at") else _dt(first["started_at"]) + timedelta(milliseconds=_duration_ms(first))
        second_start = _dt(second["started_at"])
        if first_end > second_start:
            incompatibilities.append("temporal_overlap")
        segs = {sid: _visible_segments_con(con, sid) for sid in ids}
        archives = {sid: _archives_con(con, sid) for sid in ids}
        counts = {sid: _counts_con(con, sid) for sid in ids}
        media = {sid: _media_summary(archives[sid]) for sid in ids}
        start = _dt(first["started_at"])
        end_candidates = []
        for session in sessions.values():
            if session.get("ended_at"):
                end_candidates.append(_dt(session["ended_at"]))
        end = max(end_candidates) if end_candidates else max(_dt(s["started_at"]) for s in sessions.values())
        warnings = [
            f"session:{sid}:audio_archive_missing:{archive_id}"
            for sid in ids for archive_id in media[sid]["missing_archive_ids"]
        ]
        audio_complete = all(media[sid]["audio_available"] for sid in ids)
        if any(media[sid]["audio_available"] for sid in ids) and not audio_complete:
            warnings.append("partial_audio_coverage:merged_result_will_be_transcript_only")
        pending_batches = [
            {"session_id": int(r["session_id"]), "job_id": str(r["id"]), "state": str(r["state"])}
            for r in con.execute(
                "SELECT id,session_id,state FROM batch_transcriptions WHERE session_id IN (?,?) AND state='pending' ORDER BY created_at,id",
                (ids[0], ids[1]),
            ).fetchall()
        ]
        return {
            "operation": "merge",
            "dry_run": True,
            "session_ids": ids,
            "order": order_ids,
            "compatible": not incompatibilities,
            "incompatibilities": incompatibilities,
            "result": {
                "segment_count": sum(len(segs[sid]) for sid in ids),
                "duration_ms": max(0, round((end - start).total_seconds() * 1000)),
                "audio_available": audio_complete,
            },
            "documents_preserved_on_sources": sum(counts[sid]["documents"] for sid in ids),
            "attachments_preserved_on_sources": sum(counts[sid]["attachments"] for sid in ids),
            "batch_transcriptions_preserved_on_sources": sum(counts[sid]["batch_transcriptions"] for sid in ids),
            "new_batch_required": audio_complete,
            "pending_batch_jobs_to_cancel": pending_batches,
            "new_batch_will_be_enqueued": bool(audio_complete),
            "audio": media,
            "warnings": warnings,
        }


def _derived_media_path(src: Path, operation_id: str, tag: str, *, force_wav: bool = False) -> Path:
    suffix = ".wav" if force_wav else (src.suffix or ".wav")
    candidate = src.with_name(f"{src.stem}.struct-{operation_id}-{tag}{suffix}")
    i = 1
    while candidate.exists():
        candidate = src.with_name(f"{src.stem}.struct-{operation_id}-{tag}-{i}{suffix}")
        i += 1
    return candidate


def _clone_media(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)



def _clip_media(src: Path, dst: Path, start_ms: int, end_ms: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() == ".wav":
        clip_wav_ms(src, dst, start_ms, end_ms)
        return
    duration_ms = max(0, int(end_ms) - int(start_ms))
    proc = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
            "-ss", f"{max(0, start_ms) / 1000:.3f}",
            "-t", f"{duration_ms / 1000:.3f}",
            "-i", str(src),
            "-vn", "-acodec", "pcm_s16le", str(dst),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "ffmpeg_clip_failed")


def _prepare_split_media(archives: list[dict[str, Any]], *, cut_abs: datetime, operation_id: str) -> tuple[dict[str, list[dict[str, Any]]], list[Path]]:
    prepared: dict[str, list[dict[str, Any]]] = {"left": [], "right": []}
    created: list[Path] = []
    try:
        for archive in archives:
            src = Path(str(archive.get("audio_path") or ""))
            if not src.is_file():
                continue
            astart, aend = _archive_bounds(archive)
            total_ms = max(0, round((aend - astart).total_seconds() * 1000))
            for side, lo, hi, tag in [
                ("left", astart, min(aend, cut_abs), "L"),
                ("right", max(astart, cut_abs), aend, "R"),
            ]:
                if hi <= lo:
                    continue
                start_ms = max(0, round((lo - astart).total_seconds() * 1000))
                end_ms = max(start_ms, round((hi - astart).total_seconds() * 1000))
                whole = start_ms == 0 and end_ms >= total_ms
                dst = _derived_media_path(src, operation_id, f"{tag}-{archive['id']}", force_wav=not whole and src.suffix.lower() != ".wav")
                if whole:
                    _clone_media(src, dst)
                else:
                    _clip_media(src, dst, start_ms, end_ms)
                created.append(dst)
                prepared[side].append({
                    "source_archive_id": int(archive["id"]),
                    "source_kind": archive.get("source_kind"),
                    "source_node": archive.get("source_node"),
                    "audio_path": str(dst),
                    "started_at": lo.isoformat(),
                    "ended_at": hi.isoformat(),
                    "duration_ms": max(0, round((hi - lo).total_seconds() * 1000)),
                    "size_bytes": dst.stat().st_size,
                })
        return prepared, created
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _prepare_merge_media(archives_by_session: dict[int, list[dict[str, Any]]], *, operation_id: str) -> tuple[list[dict[str, Any]], list[Path]]:
    prepared: list[dict[str, Any]] = []
    created: list[Path] = []
    try:
        for sid, archives in archives_by_session.items():
            for archive in archives:
                src = Path(str(archive.get("audio_path") or ""))
                if not src.is_file():
                    continue
                dst = _derived_media_path(src, operation_id, f"M-{sid}-{archive['id']}")
                _clone_media(src, dst)
                created.append(dst)
                prepared.append({
                    "source_session_id": sid,
                    "source_archive_id": int(archive["id"]),
                    "source_kind": archive.get("source_kind"),
                    "source_node": archive.get("source_node"),
                    "audio_path": str(dst),
                    "started_at": archive.get("started_at"),
                    "ended_at": archive.get("ended_at"),
                    "duration_ms": int(archive.get("duration_ms") or 0),
                    "size_bytes": dst.stat().st_size,
                })
        return prepared, created
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _insert_session_con(con, source: dict[str, Any], *, title: str | None, started_at: str, ended_at: str | None, operation_id: str, lineage: dict[str, Any]) -> int:
    try:
        metadata = json.loads(str(source.get("source_metadata_json") or "{}"))
        if not isinstance(metadata, dict):
            metadata = {}
    except Exception:
        metadata = {}
    metadata["structure"] = lineage
    cur = con.execute(
        """INSERT INTO sessions(origin,title,started_at,ended_at,status,source_metadata_json,keep_audio,structure_operation_id)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            source["origin"], title, started_at, ended_at, "closed",
            json.dumps(metadata, ensure_ascii=False), int(source.get("keep_audio") or 0), operation_id,
        ),
    )
    return int(cur.lastrowid)


def _insert_archives_con(con, session_id: int, prepared: list[dict[str, Any]]) -> dict[int, int]:
    mapping: dict[int, int] = {}
    for item in prepared:
        cur = con.execute(
            """INSERT INTO session_audio_archives(session_id,stream_id,source_kind,source_node,audio_path,started_at,ended_at,duration_ms,size_bytes,state,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,'retained',?)""",
            (
                session_id, None, item.get("source_kind"), item.get("source_node"), item["audio_path"],
                item["started_at"], item.get("ended_at"), int(item.get("duration_ms") or 0), int(item.get("size_bytes") or 0), now_iso(),
            ),
        )
        mapping[int(item["source_archive_id"])] = int(cur.lastrowid)
    return mapping


def _segment_insert_columns(con) -> list[str]:
    names = [str(r[1]) for r in con.execute("PRAGMA table_info(segments)").fetchall()]
    return [x for x in names if x not in {"id", "session_id"}]


def _copy_segments_con(
    con,
    *,
    source_session_id: int,
    result_session_id: int,
    time_offset_ms: int,
    archive_map: dict[int, int],
    cluster_map: dict[str, str],
    namespace_raw: bool,
) -> dict[int, int]:
    rows = _visible_segments_con(con, source_session_id)
    columns = _segment_insert_columns(con)
    id_map: dict[int, int] = {}
    for row in rows:
        item = dict(row)
        old_id = int(item["id"])
        item["started_at_ms"] = int(item["started_at_ms"]) + int(time_offset_ms)
        item["ended_at_ms"] = int(item["ended_at_ms"]) + int(time_offset_ms)
        old_raw = item.get("session_speaker")
        old_cluster = item.get("speaker_cluster")
        item["structure_source_session_id"] = source_session_id
        item["structure_source_session_speaker"] = old_raw
        if namespace_raw and old_raw:
            item["session_speaker"] = f"{source_session_id}:{old_raw}"
        if old_cluster:
            item["speaker_cluster"] = cluster_map.get(str(old_cluster), str(old_cluster))
        old_archive = item.get("source_audio_archive_id")
        item["source_audio_archive_id"] = archive_map.get(int(old_archive)) if old_archive is not None else None
        item["is_duplicate"] = 0
        item["duplicate_of_segment_id"] = None
        item["is_superseded"] = 0
        item["parent_segment_id"] = None
        item["split_index"] = None
        item["split_operation_id"] = None
        values = [item.get(col) for col in columns]
        placeholders = ",".join("?" for _ in columns)
        cur = con.execute(
            f"INSERT INTO segments(session_id,{','.join(columns)}) VALUES (?,{placeholders})",
            [result_session_id, *values],
        )
        id_map[old_id] = int(cur.lastrowid)
    return id_map


def _copy_speaker_state_con(
    con,
    *,
    source_session_id: int,
    result_session_id: int,
    segment_id_map: dict[int, int],
    cluster_map: dict[str, str],
    namespace_raw: bool,
) -> None:
    now = now_iso()
    allowed_raw: set[str] = set()
    if segment_id_map:
        marks = ",".join("?" for _ in segment_id_map)
        allowed_raw = {str(r[0]) for r in con.execute(
            f"SELECT DISTINCT session_speaker FROM segments WHERE id IN ({marks}) AND session_speaker IS NOT NULL",
            list(segment_id_map.keys()),
        ).fetchall()}
    aliases = con.execute("SELECT session_speaker,display_name FROM session_speaker_aliases WHERE session_id=?", (source_session_id,)).fetchall()
    for alias in aliases:
        key = str(alias[0])
        if key in cluster_map:
            mapped = cluster_map[key]
        elif key in allowed_raw:
            mapped = f"{source_session_id}:{key}" if namespace_raw else key
        else:
            continue
        con.execute(
            "INSERT OR REPLACE INTO session_speaker_aliases(session_id,session_speaker,display_name,updated_at) VALUES (?,?,?,?)",
            (result_session_id, mapped, alias[1], now),
        )

    for old_cluster, new_cluster in cluster_map.items():
        con.execute(
            "INSERT OR IGNORE INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",
            (result_session_id, new_cluster, now),
        )
    cluster_ids = {str(r[0]): int(r[1]) for r in con.execute(
        "SELECT label,id FROM session_speaker_clusters WHERE session_id=?", (result_session_id,)
    ).fetchall()}
    members = con.execute(
        """SELECT m.raw_speaker,c.label,m.confidence,m.evidence_json
           FROM session_speaker_members m JOIN session_speaker_clusters c ON c.id=m.cluster_id
           WHERE m.session_id=?""",
        (source_session_id,),
    ).fetchall()
    for member in members:
        old_cluster = str(member[1])
        if old_cluster not in cluster_map:
            continue
        new_cluster = cluster_map[old_cluster]
        raw = str(member[0])
        if allowed_raw and raw not in allowed_raw:
            continue
        if namespace_raw:
            raw = f"{source_session_id}:{raw}"
        cid = cluster_ids.get(new_cluster)
        if cid is None:
            continue
        con.execute(
            """INSERT OR REPLACE INTO session_speaker_members(session_id,raw_speaker,cluster_id,confidence,evidence_json,updated_at)
               VALUES (?,?,?,?,?,?)""",
            (result_session_id, raw, cid, float(member[2] or 0), member[3] or "[]", now),
        )

    rejections = con.execute(
        "SELECT speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at FROM speaker_match_rejections WHERE session_id=?",
        (source_session_id,),
    ).fetchall()
    for row in rejections:
        if str(row[0]) not in cluster_map:
            continue
        cluster = cluster_map[str(row[0])]
        con.execute(
            """INSERT OR IGNORE INTO speaker_match_rejections(session_id,speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            (result_session_id, cluster, int(row[1]), row[2], row[3], row[4], row[5]),
        )

    if segment_id_map:
        placeholders = ",".join("?" for _ in segment_id_map)
        samples = con.execute(
            f"SELECT * FROM speaker_audio_samples WHERE segment_id IN ({placeholders}) ORDER BY id",
            list(segment_id_map.keys()),
        ).fetchall()
        for sample in samples:
            item = dict(sample)
            old_seg = int(item["segment_id"])
            raw = item.get("raw_speaker")
            cluster = item.get("speaker_cluster")
            if namespace_raw and raw:
                raw = f"{source_session_id}:{raw}"
            if cluster:
                cluster = cluster_map.get(str(cluster), str(cluster))
            con.execute(
                """INSERT INTO speaker_audio_samples(session_id,segment_id,raw_speaker,speaker_cluster,audio_path,duration_ms,quality,source_kind,created_at,learning_generation)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    result_session_id, segment_id_map[old_seg], raw, cluster, item["audio_path"],
                    int(item["duration_ms"]), item.get("quality"), item.get("source_kind"), item["created_at"], int(item.get("learning_generation") or 0),
                ),
            )


def _cluster_map_for_source_con(con, session_id: int, *, prefix_index: int = 0) -> dict[str, str]:
    labels = [str(r[0]) for r in con.execute(
        """SELECT DISTINCT speaker_cluster FROM segments
           WHERE session_id=? AND speaker_cluster IS NOT NULL AND speaker_cluster<>''
             AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0
           ORDER BY speaker_cluster""",
        (session_id,),
    ).fetchall()]
    if not labels:
        labels = [str(r[0]) for r in con.execute(
            "SELECT label FROM session_speaker_clusters WHERE session_id=? ORDER BY id", (session_id,)
        ).fetchall()]
    if prefix_index <= 0:
        return {label: label for label in labels}
    return {label: f"S{prefix_index + i}" for i, label in enumerate(labels)}


def split_session(
    path: Path,
    session_id: int,
    *,
    before_segment_id: int,
    dry_run: bool = True,
    left_title: str | None = None,
    right_title: str | None = None,
) -> dict[str, Any]:
    plan = split_session_plan(path, session_id, before_segment_id=before_segment_id)
    if dry_run:
        return plan
    operation_id = f"sso-{uuid.uuid4().hex}"
    created_media: list[Path] = []
    try:
        with read_connection(path) as con:
            session = _load_session_con(con, int(session_id))
            archives = _archives_con(con, int(session_id))
        cut_abs = _dt(session["started_at"]) + timedelta(milliseconds=int(plan["cut_at_ms"]))
        try:
            prepared, created_media = _prepare_split_media(archives, cut_abs=cut_abs, operation_id=operation_id)
        except Exception as exc:
            raise SessionStructureError("session_audio_cannot_be_split", "Impossible de découper l'audio de session", 422, {"error": str(exc)}) from exc

        with connection(path) as con:
            current = _load_session_con(con, int(session_id))
            _ensure_editable_con(con, current)
            boundary = con.execute(
                "SELECT 1 FROM segments WHERE id=? AND session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0",
                (int(before_segment_id), int(session_id)),
            ).fetchone()
            if not boundary:
                raise SessionStructureError("session_structure_changed", "Le transcript a changé depuis le dry-run", 409)
            base_title = str(current.get("title") or f"Session {session_id}").strip()
            left_sid = _insert_session_con(
                con, current,
                title=(left_title or f"{base_title} (1/2)").strip(),
                started_at=str(current["started_at"]),
                ended_at=cut_abs.isoformat(),
                operation_id=operation_id,
                lineage={"operation_id": operation_id, "operation": "split", "source_session_id": int(session_id), "side": "left"},
            )
            right_ended = str(current.get("ended_at") or _iso_add_ms(str(current["started_at"]), _duration_ms(current)))
            right_sid = _insert_session_con(
                con, current,
                title=(right_title or f"{base_title} (2/2)").strip(),
                started_at=cut_abs.isoformat(),
                ended_at=right_ended,
                operation_id=operation_id,
                lineage={"operation_id": operation_id, "operation": "split", "source_session_id": int(session_id), "side": "right"},
            )
            left_archives = _insert_archives_con(con, left_sid, prepared["left"])
            right_archives = _insert_archives_con(con, right_sid, prepared["right"])
            # Copy active transcript independently to each side.
            left_rows = [dict(r) for r in con.execute(
                "SELECT * FROM segments WHERE session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0 AND started_at_ms<? ORDER BY started_at_ms,id",
                (int(session_id), int(plan["cut_at_ms"])),
            ).fetchall()]
            right_rows = [dict(r) for r in con.execute(
                "SELECT * FROM segments WHERE session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0 AND started_at_ms>=? ORDER BY started_at_ms,id",
                (int(session_id), int(plan["cut_at_ms"])),
            ).fetchall()]
            # _copy_segments_con normally selects all visible rows; temporarily use
            # exact helper through a local filter by creating mappings manually.
            all_rows = {int(r["id"]): r for r in _visible_segments_con(con, int(session_id))}
            # Left: mark right rows invisible to the helper using an explicit copy loop.
            left_ids = {int(r["id"]) for r in left_rows}
            right_ids = {int(r["id"]) for r in right_rows}

            def copy_subset(rows_subset, result_sid, offset, amap):
                columns = _segment_insert_columns(con)
                out = {}
                for row in rows_subset:
                    item = dict(row); old_id = int(item["id"])
                    item["started_at_ms"] = int(item["started_at_ms"]) + offset
                    item["ended_at_ms"] = int(item["ended_at_ms"]) + offset
                    item["structure_source_session_id"] = int(session_id)
                    item["structure_source_session_speaker"] = item.get("session_speaker")
                    old_archive = item.get("source_audio_archive_id")
                    item["source_audio_archive_id"] = amap.get(int(old_archive)) if old_archive is not None else None
                    item["is_duplicate"] = 0; item["duplicate_of_segment_id"] = None; item["is_superseded"] = 0
                    item["parent_segment_id"] = None; item["split_index"] = None; item["split_operation_id"] = None
                    vals=[item.get(c) for c in columns]; ph=','.join('?' for _ in columns)
                    cur=con.execute(f"INSERT INTO segments(session_id,{','.join(columns)}) VALUES (?,{ph})", [result_sid,*vals])
                    out[old_id]=int(cur.lastrowid)
                return out

            left_seg_map = copy_subset(left_rows, left_sid, 0, left_archives)
            right_seg_map = copy_subset(right_rows, right_sid, -int(plan["cut_at_ms"]), right_archives)
            left_clusters = {str(r["speaker_cluster"]): str(r["speaker_cluster"]) for r in left_rows if r.get("speaker_cluster")}
            right_clusters = {str(r["speaker_cluster"]): str(r["speaker_cluster"]) for r in right_rows if r.get("speaker_cluster")}
            _copy_speaker_state_con(con, source_session_id=int(session_id), result_session_id=left_sid, segment_id_map=left_seg_map, cluster_map=left_clusters, namespace_raw=False)
            _copy_speaker_state_con(con, source_session_id=int(session_id), result_session_id=right_sid, segment_id_map=right_seg_map, cluster_map=right_clusters, namespace_raw=False)
            con.execute("UPDATE sessions SET superseded_by_operation_id=? WHERE id=?", (operation_id, int(session_id)))
            result = {
                "operation_id": operation_id,
                "operation": "split",
                "dry_run": False,
                "source_session_id": int(session_id),
                "before_segment_id": int(before_segment_id),
                "cut_at_ms": int(plan["cut_at_ms"]),
                "result_session_ids": [left_sid, right_sid],
                "left_session_id": left_sid,
                "right_session_id": right_sid,
                "audio_archives_created": len(prepared["left"]) + len(prepared["right"]),
                "documents_preserved_on_source": plan["documents_preserved_on_source"],
                "attachments_preserved_on_source": plan["attachments_preserved_on_source"],
                "batch_transcriptions_preserved_on_source": plan["batch_transcriptions_preserved_on_source"],
                "new_batch_required": bool(prepared["left"] or prepared["right"]),
                "warnings": plan["warnings"],
            }
            con.execute(
                """INSERT INTO session_structure_operations(id,operation_type,state,source_session_ids_json,result_session_ids_json,payload_json,result_json,created_at,completed_at)
                   VALUES (?,'split','completed',?,?,?,?,?,?)""",
                (
                    operation_id, json.dumps([int(session_id)]), json.dumps([left_sid, right_sid]),
                    json.dumps({"before_segment_id": int(before_segment_id), "cut_at_ms": int(plan["cut_at_ms"])}, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False), now_iso(), now_iso(),
                ),
            )
        return result
    except Exception:
        for media in created_media:
            media.unlink(missing_ok=True)
        raise


def merge_sessions(
    path: Path,
    session_ids: list[int],
    *,
    order: list[int] | None = None,
    dry_run: bool = True,
    title: str | None = None,
) -> dict[str, Any]:
    plan = merge_sessions_plan(path, session_ids, order=order)
    if dry_run:
        return plan
    if not plan["compatible"]:
        raise SessionStructureError("sessions_not_mergeable", "Les sessions ne sont pas compatibles avec le merge v1", 409, {"incompatibilities": plan["incompatibilities"]})
    order_ids = [int(x) for x in plan["order"]]
    operation_id = f"sso-{uuid.uuid4().hex}"
    created_media: list[Path] = []
    try:
        with read_connection(path) as con:
            sessions = {sid: _load_session_con(con, sid) for sid in order_ids}
            archives = {sid: _archives_con(con, sid) for sid in order_ids}
        try:
            # Never expose a partially covered merged session as batchable audio.
            # If one source session has no usable archive, keep the merged result
            # transcript-only; source-session media remains available for audit.
            if plan["result"]["audio_available"]:
                prepared, created_media = _prepare_merge_media(archives, operation_id=operation_id)
            else:
                prepared, created_media = [], []
        except Exception as exc:
            raise SessionStructureError("session_audio_cannot_be_merged", "Impossible de préparer l'audio de la session fusionnée", 422, {"error": str(exc)}) from exc

        with connection(path) as con:
            current = {sid: _load_session_con(con, sid) for sid in order_ids}
            for session in current.values():
                _ensure_editable_con(con, session, allow_pending_batch=True)
            cancelled_pending_batch_ids = cancel_pending_batches_for_sessions_con(
                con, order_ids, reason="superseded_by_merge"
            )
            first, second = current[order_ids[0]], current[order_ids[1]]
            first_end = _dt(first["ended_at"]) if first.get("ended_at") else _dt(first["started_at"]) + timedelta(milliseconds=_duration_ms(first))
            if _dt(first["started_at"]) > _dt(second["started_at"]) or first_end > _dt(second["started_at"]):
                raise SessionStructureError("session_structure_changed", "Les dates des sessions ne correspondent plus au dry-run", 409)
            result_start = _dt(first["started_at"])
            end_candidates = [
                _dt(x["ended_at"]) if x.get("ended_at")
                else _dt(x["started_at"]) + timedelta(milliseconds=_duration_ms(x))
                for x in current.values()
            ]
            result_end = max(end_candidates)
            base_title = title or " + ".join(str(current[sid].get("title") or f"Session {sid}").strip() for sid in order_ids)
            merged_sid = _insert_session_con(
                con, first,
                title=base_title[:500],
                started_at=result_start.isoformat(),
                ended_at=result_end.isoformat(),
                operation_id=operation_id,
                lineage={"operation_id": operation_id, "operation": "merge", "source_session_ids": order_ids, "order": order_ids},
            )
            archive_map_by_source: dict[int, dict[int, int]] = {sid: {} for sid in order_ids}
            for item in prepared:
                amap = _insert_archives_con(con, merged_sid, [item])
                archive_map_by_source[int(item["source_session_id"])].update(amap)

            # Create unique cluster labels per source session, never equating S1/S2 by name.
            cluster_maps: dict[int, dict[str, str]] = {}
            next_idx = 1
            for sid in order_ids:
                labels = _cluster_map_for_source_con(con, sid)
                cmap = {label: f"S{next_idx + i}" for i, label in enumerate(labels)}
                cluster_maps[sid] = cmap
                next_idx += len(labels)

            copied_segments = 0
            for sid in order_ids:
                offset = round((_dt(current[sid]["started_at"]) - result_start).total_seconds() * 1000)
                seg_map = _copy_segments_con(
                    con,
                    source_session_id=sid,
                    result_session_id=merged_sid,
                    time_offset_ms=offset,
                    archive_map=archive_map_by_source[sid],
                    cluster_map=cluster_maps[sid],
                    namespace_raw=True,
                )
                copied_segments += len(seg_map)
                _copy_speaker_state_con(
                    con,
                    source_session_id=sid,
                    result_session_id=merged_sid,
                    segment_id_map=seg_map,
                    cluster_map=cluster_maps[sid],
                    namespace_raw=True,
                )
            con.executemany("UPDATE sessions SET superseded_by_operation_id=? WHERE id=?", [(operation_id, sid) for sid in order_ids])
            result = {
                "operation_id": operation_id,
                "operation": "merge",
                "dry_run": False,
                "source_session_ids": order_ids,
                "result_session_id": merged_sid,
                "result_session_ids": [merged_sid],
                "segment_count": copied_segments,
                "audio_archives_created": len(prepared),
                "documents_preserved_on_sources": plan["documents_preserved_on_sources"],
                "attachments_preserved_on_sources": plan["attachments_preserved_on_sources"],
                "batch_transcriptions_preserved_on_sources": plan["batch_transcriptions_preserved_on_sources"],
                "pending_batch_jobs_cancelled": cancelled_pending_batch_ids,
                "new_batch_required": bool(prepared),
                "new_batch_will_be_enqueued": bool(prepared),
                "warnings": plan["warnings"],
            }
            con.execute(
                """INSERT INTO session_structure_operations(id,operation_type,state,source_session_ids_json,result_session_ids_json,payload_json,result_json,created_at,completed_at)
                   VALUES (?,'merge','completed',?,?,?,?,?,?)""",
                (
                    operation_id, json.dumps(order_ids), json.dumps([merged_sid]),
                    json.dumps({"session_ids": order_ids, "order": order_ids}, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False), now_iso(), now_iso(),
                ),
            )
        return result
    except Exception:
        for media in created_media:
            media.unlink(missing_ok=True)
        raise


def list_session_structure_operations(path: Path, *, limit: int = 100, offset:int=0, with_page:bool=False) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    with read_connection(path) as con:
        total=int(con.execute("SELECT count(*) FROM session_structure_operations").fetchone()[0]) if with_page else 0
        rows = con.execute(
            "SELECT * FROM session_structure_operations ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (page_limit,page_offset)
        ).fetchall()
    items=[_decode_operation(dict(row)) for row in rows]
    if with_page:return {"items":items,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return items

def get_session_structure_operation(path: Path, operation_id: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT * FROM session_structure_operations WHERE id=?", (str(operation_id),)).fetchone()
    return _decode_operation(dict(row)) if row else None


def _decode_operation(item: dict[str, Any]) -> dict[str, Any]:
    pairs = {
        "source_session_ids_json": ("source_session_ids", []),
        "result_session_ids_json": ("result_session_ids", []),
        "payload_json": ("payload", {}),
        "result_json": ("result", {}),
    }
    for key, (target, fallback) in pairs.items():
        raw = item.pop(key, None)
        try:
            item[target] = json.loads(str(raw)) if raw not in {None, ""} else fallback
        except Exception:
            item[target] = fallback
    return item
