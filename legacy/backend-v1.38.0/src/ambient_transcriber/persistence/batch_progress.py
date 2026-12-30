from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from ..util import now_iso
from .db import connection, read_connection


def _metrics(con: sqlite3.Connection, batch_id: str, total: float) -> dict[str, Any]:
    agg = con.execute(
        """SELECT COUNT(*) AS chunks,
                  COALESCE(SUM(MAX(0,clip_end_ms-clip_start_ms)),0) AS processed_ms,
                  COALESCE(SUM(processing_seconds),0) AS elapsed
           FROM batch_transcription_chunks WHERE batch_transcription_id=?""",
        (batch_id,),
    ).fetchone()
    processed = min(total, max(0.0, float(agg["processed_ms"] or 0) / 1000.0)) if total > 0 else 0.0
    remaining = max(0.0, total - processed) if total > 0 else None
    progress = min(1.0, processed / total) if total > 0 else None
    elapsed = max(0.0, float(agg["elapsed"] or 0.0))
    rtf = (elapsed / processed) if processed > 0 and elapsed > 0 else None
    eta = round(remaining * rtf) if remaining is not None and rtf is not None else None
    return {
        "processed": processed,
        "remaining": remaining,
        "progress": progress,
        "elapsed": elapsed,
        "rtf": rtf,
        "eta": eta,
        "chunks": int(agg["chunks"] or 0),
    }


def initialize(path: Path, batch_id: str, *, audio_total_seconds: float, chunk_count: int) -> sqlite3.Row:
    total = max(0.0, float(audio_total_seconds))
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone():
            raise KeyError("batch_transcription")
        m = _metrics(con, batch_id, total)
        con.execute(
            """UPDATE batch_transcriptions
               SET audio_total_seconds=?,audio_processed_seconds=?,audio_remaining_seconds=?,
                   progress=?,eta_seconds=?,current_chunk=?,chunk_count=?,effective_rtf=?,
                   processing_elapsed_seconds=?,updated_at=? WHERE id=?""",
            (total, m["processed"], m["remaining"], m["progress"], m["eta"], m["chunks"],
             max(0, int(chunk_count)), m["rtf"], m["elapsed"], now_iso(), batch_id),
        )
        return con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()


def list_checkpoints(path: Path, batch_id: str) -> list[dict[str, Any]]:
    with read_connection(path) as con:
        rows = con.execute(
            """SELECT * FROM batch_transcription_chunks
               WHERE batch_transcription_id=? ORDER BY archive_id,clip_start_ms,clip_end_ms""",
            (batch_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for key, default in (("segments_json", []), ("warnings_json", []), ("cluster_state_json", {})):
            raw = item.pop(key, None)
            try:
                item[key.removesuffix("_json")] = json.loads(raw or json.dumps(default))
            except (TypeError, ValueError, json.JSONDecodeError):
                item[key.removesuffix("_json")] = default
        out.append(item)
    return out


def save_checkpoint(
    path: Path,
    batch_id: str,
    *,
    archive_id: int,
    clip_start_ms: int,
    clip_end_ms: int,
    segments: list[dict[str, Any]],
    warnings: list[str],
    cluster_state: dict[str, Any],
    processing_seconds: float,
    stt_engine: str,
) -> sqlite3.Row:
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        job = con.execute("SELECT audio_total_seconds FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not job:
            raise KeyError("batch_transcription")
        con.execute(
            """INSERT OR IGNORE INTO batch_transcription_chunks(
                   batch_transcription_id,archive_id,clip_start_ms,clip_end_ms,segments_json,
                   warnings_json,cluster_state_json,processing_seconds,stt_engine,completed_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (batch_id, int(archive_id), max(0, int(clip_start_ms)), max(0, int(clip_end_ms)),
             json.dumps(segments, ensure_ascii=False), json.dumps(warnings, ensure_ascii=False),
             json.dumps(cluster_state, ensure_ascii=False), max(0.0, float(processing_seconds)),
             str(stt_engine or ""), now_iso()),
        )
        total = max(0.0, float(job["audio_total_seconds"] or 0.0))
        m = _metrics(con, batch_id, total)
        con.execute(
            """UPDATE batch_transcriptions
               SET audio_processed_seconds=?,audio_remaining_seconds=?,progress=?,eta_seconds=?,
                   current_chunk=?,effective_rtf=?,processing_elapsed_seconds=?,updated_at=? WHERE id=?""",
            (m["processed"], m["remaining"], m["progress"], m["eta"], m["chunks"],
             m["rtf"], m["elapsed"], now_iso(), batch_id),
        )
        return con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
