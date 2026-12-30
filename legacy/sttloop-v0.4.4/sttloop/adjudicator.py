from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .adjudicator_api import (
    AdjudicatorAuthError,
    AdjudicatorQuotaExceeded,
    AdjudicatorTemporaryError,
    adjudicate_chat,
)
from .config import Settings
from .db import db

SYSTEM_PROMPT = """Tu es un arbitre de transcription audio en français. Tu n'entends PAS l'audio : tu compares seulement plusieurs hypothèses STT et le contexte textuel voisin.
Règles impératives :
- Ne transforme jamais une phrase en français plus élégant : conserve ce qui a vraisemblablement été prononcé.
- N'invente aucun mot, nom propre, numéro ou acronyme absent des hypothèses/contexte/glossaire.
- Si le doute reste réel, choisis l'hypothèse la moins spéculative et mets confidence='uncertain'.
- Utilise le contexte seulement pour départager des formes acoustiquement/textuellement plausibles.
- Réponds par UN SEUL objet JSON, sans markdown, avec exactement :
  suggested_text (string), confidence ('high'|'medium'|'uncertain'), reason (courte string), uncertain_tokens (liste de strings).
"""


def _glossary(settings: Settings) -> str:
    path = settings.adjudicator_glossary_file
    if not path or not path.exists():
        return ""
    lines = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
        if len(lines) >= 150:
            break
    return "\n".join(lines)[:5000]


def _neighbor_context(con, row, neighbors: int) -> str:
    if neighbors <= 0:
        return ""
    all_rows = con.execute(
        """SELECT id,start,end,teacher_text,local_text FROM segments
           WHERE file_id=? AND (teacher_text IS NOT NULL OR local_text<>'') ORDER BY start,id""",
        (row["file_id"],),
    ).fetchall()
    idx = next((i for i, r in enumerate(all_rows) if r["id"] == row["id"]), None)
    if idx is None:
        return ""
    out = []
    lo = max(0, idx - neighbors)
    hi = min(len(all_rows), idx + neighbors + 1)
    for i in range(lo, hi):
        r = all_rows[i]
        if r["id"] == row["id"]:
            continue
        label = "avant" if i < idx else "après"
        txt = (r["teacher_text"] or r["local_text"] or "").strip()
        if txt:
            out.append(f"{label} [{float(r['start']):.1f}-{float(r['end']):.1f}s] : {txt}")
    return "\n".join(out)


def _input_payload(settings: Settings, con, row) -> tuple[dict, str]:
    payload = {
        "teacher": (row["teacher_text"] or "").strip(),
        "local_whisper": (row["local_text"] or "").strip(),
        "student_vosk": (row["student_text"] or "").strip(),
        "context": _neighbor_context(con, row, settings.adjudicator_context_neighbors),
        "glossary": _glossary(settings),
        "provider": settings.adjudicator_provider,
        "model": settings.adjudicator_model,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return payload, digest


def _user_prompt(payload: dict) -> str:
    parts = [
        "Segment à arbitrer :",
        f"PROFESSEUR_STT: {payload['teacher']}",
        f"FASTER_WHISPER_LOCAL: {payload['local_whisper']}",
    ]
    if payload.get("student_vosk"):
        parts.append(f"VOSK_ETUDIANT: {payload['student_vosk']}")
    if payload.get("context"):
        parts.extend(["", "CONTEXTE VOISIN :", payload["context"]])
    if payload.get("glossary"):
        parts.extend(["", "GLOSSAIRE METIER POSSIBLE (ne pas forcer son usage) :", payload["glossary"]])
    parts.extend([
        "",
        "Propose la transcription la plus vraisemblable. Si les données ne permettent pas de trancher, indique confidence='uncertain'.",
    ])
    return "\n".join(parts)


def adjudicate_review(
    settings: Settings,
    *,
    batch: int | None = None,
    count: int = 50,
    force: bool = False,
    stop_event=None,
) -> tuple[int, int, int, str | None]:
    """Generate LLM suggestions for pending human-review rows only.

    Returns (ok, failed, skipped, stop_reason). Suggestions never write human_text.
    """
    if not settings.adjudicator_enabled:
        return 0, 0, 0, None
    if not settings.adjudicator_api_key:
        raise RuntimeError(f"Clé arbitre LLM absente pour provider={settings.adjudicator_provider}")

    with db(settings.db_path) as con:
        params: list[object] = []
        where = "s.review_batch IS NOT NULL AND s.review_status IS NULL AND s.teacher_text IS NOT NULL"
        if batch is not None:
            where += " AND s.review_batch=?"
            params.append(batch)
        rows = con.execute(
            f"""SELECT s.*,f.relpath FROM segments s JOIN audio_files f ON f.id=s.file_id
                WHERE {where} ORDER BY s.priority DESC,s.id LIMIT ?""",
            (*params, max(1, count * 4)),
        ).fetchall()

    ok = failed = skipped = 0
    stop_reason = None
    for row in rows:
        if ok + failed >= count:
            break
        if stop_event is not None and stop_event.is_set():
            stop_reason = "arrêt demandé"
            break
        local_dis = float(row["disagreement"] or 0.0)
        student_dis = float(row["student_disagreement"] or 0.0) if row["student_disagreement"] is not None else 0.0
        if not force and max(local_dis, student_dis) < settings.adjudicator_disagreement_threshold:
            skipped += 1
            continue
        with db(settings.db_path) as con:
            payload, digest = _input_payload(settings, con, row)
        if not force and row["adjudicator_text"] and row["adjudicator_input_hash"] == digest:
            skipped += 1
            continue
        try:
            result, raw = adjudicate_chat(
                db_path=settings.db_path,
                segment_id=int(row["id"]),
                provider=settings.adjudicator_provider,
                api_key=settings.adjudicator_api_key,
                base_url=settings.adjudicator_base_url,
                model=settings.adjudicator_model,
                system_prompt=SYSTEM_PROMPT,
                user_prompt=_user_prompt(payload),
                rpm_limit=settings.adjudicator_rpm,
                rpd_limit=settings.adjudicator_rpd,
                timeout_s=settings.adjudicator_timeout_s,
                stop_event=stop_event,
            )
            with db(settings.db_path) as con:
                con.execute(
                    """UPDATE segments SET adjudicator_text=?,adjudicator_confidence=?,adjudicator_confidence_label=?,
                       adjudicator_reason=?,adjudicator_uncertain=?,adjudicator_raw_json=?,adjudicator_model=?,
                       adjudicator_provider=?,adjudicator_at=CURRENT_TIMESTAMP,adjudicator_error=NULL,adjudicator_input_hash=?
                       WHERE id=?""",
                    (
                        result["suggested_text"], result["confidence"], result["confidence_label"], result["reason"],
                        json.dumps(result["uncertain_tokens"], ensure_ascii=False), json.dumps(raw, ensure_ascii=False),
                        settings.adjudicator_model, settings.adjudicator_provider, digest, row["id"],
                    ),
                )
            ok += 1
        except (AdjudicatorQuotaExceeded, AdjudicatorAuthError, AdjudicatorTemporaryError) as exc:
            stop_reason = str(exc)
            break
        except InterruptedError as exc:
            stop_reason = str(exc)
            break
        except Exception as exc:
            with db(settings.db_path) as con:
                con.execute("UPDATE segments SET adjudicator_error=? WHERE id=?", (repr(exc), row["id"]))
            failed += 1
    return ok, failed, skipped, stop_reason
