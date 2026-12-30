from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from .config import AppConfig
from .document_export import externalize_markdown
from .providers import ProviderError, chat_finish_reason, chat_text, list_models, provider_client
from .storage import (
    claim_batch_cleanup,
    complete_batch_cleanup,
    defer_batch_cleanup,
    enabled_attachment_context,
    get_batch_transcription,
    get_session,
    read_connection,
    save_batch_cleanup_progress,
)

DEFAULT_CLEANUP_PROMPT = """Tu nettoies un transcript de réunion sans le résumer.
Corrige ponctuation, casse, répétitions manifestement accidentelles et erreurs de transcription évidentes.
Préserve tous les faits, hésitations utiles, décisions, nuances et ordre du discours. N'invente rien et ne complète jamais avec le contexte documentaire.
Les documents de contexte servent uniquement à orthographier correctement noms propres, acronymes, projets et vocabulaire métier.
Retourne uniquement le fragment Markdown nettoyé, sans titre global ni commentaire."""


def _speaker_names(cfg: AppConfig, profile_ids: set[int]) -> dict[int, str]:
    if not profile_ids:
        return {}
    marks = ",".join("?" for _ in profile_ids)
    with read_connection(cfg.storage.database_path) as con:
        rows = con.execute(
            f"SELECT id,display_name FROM speaker_profiles WHERE id IN ({marks})",
            tuple(sorted(profile_ids)),
        ).fetchall()
    return {int(r["id"]): str(r["display_name"] or "").strip() for r in rows if str(r["display_name"] or "").strip()}


def _segment_lines(cfg: AppConfig, segments: list[dict[str, Any]], *, include_speakers: bool) -> list[str]:
    names = _speaker_names(cfg, {int(x["speaker_profile_id"]) for x in segments if x.get("speaker_profile_id") is not None})
    lines: list[str] = []
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        pid = seg.get("speaker_profile_id")
        speaker = names.get(int(pid)) if pid is not None else None
        speaker = speaker or str(seg.get("speaker_cluster") or seg.get("raw_speaker") or "Interlocuteur")
        if include_speakers:
            lines.append(f"**{speaker}:** {text}")
        else:
            # On conserve un marqueur interne pour que le LLM voie les changements
            # de locuteur, tout en lui demandant de ne pas les afficher en sortie.
            lines.append(f"[LOCUTEUR {speaker}] {text}")
    return lines


def _split_oversize(line: str, max_chars: int) -> list[str]:
    if len(line) <= max_chars:
        return [line]
    out: list[str] = []
    rest = line
    while len(rest) > max_chars:
        cut = rest.rfind(" ", 0, max_chars)
        if cut < max_chars // 2:
            cut = max_chars
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return out


def _chunk_lines(lines: list[str], max_chars: int) -> list[str]:
    max_chars = max(1200, int(max_chars))
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for original in lines:
        for line in _split_oversize(original, max_chars):
            addition = len(line) + (2 if current else 0)
            if current and size + addition > max_chars:
                chunks.append("\n\n".join(current))
                current = []
                size = 0
            current.append(line)
            size += len(line) + (2 if len(current) > 1 else 0)
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _resolve_provider_model(cfg: AppConfig) -> tuple[str, str]:
    ccfg = cfg.batch.transcript_cleanup
    provider = str(ccfg.provider or cfg.documents.provider or cfg.refinement.provider).strip()
    if not provider:
        raise ValueError("batch_cleanup_provider_missing")
    model = str(ccfg.model or "auto").strip()
    if not model or model == "auto":
        if provider == cfg.documents.provider and cfg.documents.model and cfg.documents.model != "auto":
            model = str(cfg.documents.model)
        elif provider == cfg.refinement.provider and cfg.refinement.model and cfg.refinement.model != "auto":
            model = str(cfg.refinement.model)
        else:
            payload = list_models(cfg, provider)
            entries = payload.get("data", []) if isinstance(payload, dict) else payload
            if not isinstance(entries, list):
                entries = []
            candidates = [x for x in entries if isinstance(x, dict) and str(x.get("id") or "").strip()]
            if not candidates:
                raise ValueError("batch_cleanup_model_missing")
            model = str(candidates[0]["id"])
    return provider, model


def _model_context_tokens(cfg: AppConfig, provider: str, model: str) -> int | None:
    explicit = int(cfg.batch.transcript_cleanup.max_input_tokens or 0)
    if explicit > 0:
        return explicit
    try:
        payload = list_models(cfg, provider)
    except ProviderError:
        return None
    entries = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return None
    row = next((x for x in entries if isinstance(x, dict) and str(x.get("id") or "") == model), None)
    if not row:
        return None
    for key in ("context_length", "context_window", "max_model_len", "max_context_length", "max_position_embeddings"):
        value = row.get(key)
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        if parsed >= 1024:
            return parsed
    return None


def _input_budget_chars(cfg: AppConfig, provider: str, model: str) -> int:
    ccfg = cfg.batch.transcript_cleanup
    tokens = _model_context_tokens(cfg, provider, model)
    if tokens is None:
        return max(4000, int(ccfg.fallback_input_chars))
    reserve = max(512, int(ccfg.max_completion_tokens)) + 1200
    usable_tokens = max(1024, tokens - reserve)
    # Approximation volontairement conservatrice pour du français + Markdown.
    return max(4000, min(400000, usable_tokens * 3))


def _cleanup_source_hash(job: dict[str, Any], *, provider: str, model: str, prompt: str, include_speakers: bool, context: str) -> str:
    raw = "\0".join([
        str(job.get("source_hash") or ""), provider, model, prompt,
        "speakers=1" if include_speakers else "speakers=0", context,
        str(job.get("raw_markdown") or ""),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _header(session: dict[str, Any], provider: str, model: str, include_speakers: bool) -> str:
    title = str(session.get("title") or f"Session {session['id']}").strip()
    speaker_note = "locuteurs affichés" if include_speakers else "locuteurs masqués"
    return (
        f"# {title}\n\n"
        f"> Transcription batch nettoyée automatiquement par LLM ({speaker_note}).\n"
        f"> Nettoyage : `{provider}` / `{Path(model).name or model}`.\n\n"
    )


def execute_batch_cleanup(cfg: AppConfig, job: dict[str, Any]) -> dict[str, Any]:
    batch_id = str(job["id"])
    full = get_batch_transcription(cfg.storage.database_path, batch_id, include_segments=True, include_cleanup_progress=True)
    if not full:
        raise KeyError("batch_transcription")
    session = get_session(cfg.storage.database_path, int(full["session_id"]))
    if not session:
        raise KeyError("session")
    provider, model = _resolve_provider_model(cfg)
    ccfg = cfg.batch.transcript_cleanup
    include_speakers = bool(cfg.batch.transcript.include_speakers)
    prompt = str(ccfg.prompt or DEFAULT_CLEANUP_PROMPT).strip()
    attachment_ids: list[int] = []
    context = ""
    if bool(ccfg.use_context_documents):
        attachment_ids, context = enabled_attachment_context(
            cfg.storage.database_path,
            int(full["session_id"]),
            max_chars=max(0, int(ccfg.context_chars)),
        )
    budget = _input_budget_chars(cfg, provider, model)
    # Le contexte auxiliaire ne doit jamais manger la majorité de la fenêtre.
    context = context[: max(0, min(len(context), budget // 3))]
    overhead = len(prompt) + len(context) + 1600
    chunk_chars = max(1200, budget - overhead)
    lines = _segment_lines(cfg, list(full.get("segments") or []), include_speakers=include_speakers)
    chunks = _chunk_lines(lines, chunk_chars)
    if not chunks:
        raise ValueError("empty_batch_transcript")
    source_hash = _cleanup_source_hash(full, provider=provider, model=model, prompt=prompt, include_speakers=include_speakers, context=context)
    progress = full.get("cleanup_progress") if isinstance(full.get("cleanup_progress"), dict) else {}
    if str(progress.get("source_hash") or "") != source_hash or int(progress.get("chunk_count") or 0) != len(chunks):
        progress = {"source_hash": source_hash, "chunk_count": len(chunks), "outputs": {}}
    outputs = progress.get("outputs") if isinstance(progress.get("outputs"), dict) else {}
    client = provider_client(cfg, provider)
    carry_chars = max(0, int(ccfg.carry_chars))
    for index, chunk in enumerate(chunks):
        key = str(index)
        if isinstance(outputs.get(key), str) and str(outputs[key]).strip():
            continue
        previous = chunks[index - 1][-carry_chars:] if index > 0 and carry_chars else ""
        speaker_instruction = (
            "Conserve les noms/labels de locuteurs présents et leurs changements."
            if include_speakers else
            "N'affiche aucun nom, label ou marqueur de locuteur dans la sortie, même s'ils sont présents dans l'entrée."
        )
        messages = [
            {"role": "system", "content": prompt + "\n" + speaker_instruction},
            {"role": "user", "content": (
                "DOCUMENTS DE CONTEXTE (orthographe seulement):\n"
                + (context or "(aucun)")
                + "\n\nCONTEXTE DE CONTINUITE (ne pas répéter dans la sortie):\n"
                + (previous or "(aucun)")
                + f"\n\nFRAGMENT {index + 1}/{len(chunks)} A NETTOYER:\n{chunk}"
            )},
        ]
        payload = client.chat_completion(
            model=model,
            messages=messages,
            temperature=float(ccfg.temperature),
            max_completion_tokens=max(256, int(ccfg.max_completion_tokens)),
        )
        if chat_finish_reason(payload) == "length":
            raise RuntimeError("batch_cleanup_truncated")
        cleaned = chat_text(payload).strip()
        if not cleaned:
            raise RuntimeError("batch_cleanup_empty")
        outputs[key] = cleaned
        progress["outputs"] = outputs
        save_batch_cleanup_progress(cfg.storage.database_path, batch_id, progress)
    body = "\n\n".join(str(outputs[str(i)]).strip() for i in range(len(chunks))).strip()
    markdown = _header(session, provider, model, include_speakers) + body + "\n"
    filename = f"transcription-batch-{batch_id[:8]}.md"
    result = complete_batch_cleanup(
        cfg.storage.database_path,
        batch_id=batch_id,
        markdown=markdown,
        provider_name=provider,
        model=model,
        prompt_text=prompt,
        source_hash=source_hash,
        attachment_ids=attachment_ids,
        filename=filename,
    )
    try:
        result["externalization"] = externalize_markdown(
            cfg, int(full["session_id"]), document_type="batch_transcript", markdown=markdown
        )
    except (OSError, ValueError) as exc:
        result["externalization"] = {"enabled": bool(cfg.documents.export.enabled), "written": False, "path": None, "error": str(exc)}
    return result


def run_one_pending_batch_cleanup(cfg: AppConfig) -> dict[str, Any] | None:
    if not bool(cfg.batch.transcript_cleanup.enabled):
        return None
    job = claim_batch_cleanup(cfg.storage.database_path)
    if not job:
        return None
    try:
        return execute_batch_cleanup(cfg, job)
    except (ProviderError, RuntimeError, ValueError, OSError, KeyError) as exc:
        attempts = max(1, int(job.get("cleanup_attempts") or 1))
        base = max(1, int(cfg.batch.transcript_cleanup.retry_initial_seconds))
        maximum = max(base, int(cfg.batch.transcript_cleanup.retry_max_seconds))
        delay = min(maximum, int(base * math.pow(2, max(0, attempts - 1))))
        return defer_batch_cleanup(
            cfg.storage.database_path,
            str(job["id"]),
            error=str(exc),
            retry_seconds=delay,
            max_attempts=max(0, int(cfg.batch.transcript_cleanup.max_attempts)),
        )
