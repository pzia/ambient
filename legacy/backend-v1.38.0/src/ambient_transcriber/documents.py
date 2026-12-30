from __future__ import annotations

import hashlib
from typing import Any

from .config import AppConfig
from .providers import chat_finish_reason, chat_text, provider_client, find_text_models, list_models
from .storage import enabled_attachment_context, get_session, get_session_document, list_session_documents, save_session_document, get_batch_transcription
from .document_export import externalize_markdown

DEFAULT_CONVERSATION_PROMPT = """Tu transformes un transcript de conversation en compte-rendu Markdown fidèle et lisible.
Conserve les locuteurs lorsqu'ils sont connus. Regroupe les interventions fragmentées, corrige seulement les erreurs manifestes de formulation et ne crée aucun fait absent.
Structure avec un titre, puis des sections temporelles ou thématiques adaptées. Les pièces jointes servent uniquement à résoudre noms, acronymes et contexte : ne présente jamais une information provenant seulement d'une pièce jointe comme si elle avait été prononcée.
Retourne uniquement du Markdown."""

DEFAULT_SUMMARY_PROMPT = """Tu produis un résumé Markdown fidèle d'une conversation, sans organiser le texte par locuteur.
Présente de façon concise : sujets abordés, faits importants, décisions/accords s'ils existent, questions ouvertes et actions explicitement évoquées. N'invente ni décision ni action.
Les pièces jointes peuvent clarifier les noms et le contexte mais distingue implicitement ce qui est réellement dit. Retourne uniquement du Markdown."""


def _resolve_model(cfg: AppConfig) -> tuple[str,str]:
    provider = cfg.documents.provider or cfg.refinement.provider
    model = cfg.documents.model
    if not model or model == "auto":
        if provider == cfg.refinement.provider and cfg.refinement.model and cfg.refinement.model != "auto":
            model = cfg.refinement.model
        else:
            models=find_text_models(list_models(cfg,provider))
            if not models: raise ValueError("document_model_missing")
            general=[m for m in models if "coder" not in str(m).lower() and "openweight-code" not in str(m).lower()]
            model=str((general or models)[0].get("id") or "")
    if not model: raise ValueError("document_model_missing")
    return provider, model


def _transcript_markdown_source(cfg: AppConfig, session_id:int) -> str:
    from .api_domain import consolidated_utterances
    items=consolidated_utterances(cfg.storage.database_path,session_id,max_gap_ms=1600)
    if items is None: raise KeyError("session")
    if not items: raise ValueError("empty_transcript")
    lines=[]
    for u in items:
        speaker=str(u.get("speaker_display") or u.get("speaker_cluster") or "Interlocuteur")
        ms=int(u.get("started_at_ms") or 0); hh=ms//3600000; mm=(ms%3600000)//60000; ss=(ms%60000)//1000
        lines.append(f"[{hh:02d}:{mm:02d}:{ss:02d}] {speaker}: {str(u.get('text') or '').strip()}")
    return "\n".join(lines)



def _elapsed_hms(ms: int) -> str:
    total = max(0, int(ms)) // 1000
    hh, rem = divmod(total, 3600)
    mm, ss = divmod(rem, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def render_raw_transcript_markdown(cfg: AppConfig, session_id: int, *, timestamps: bool = True) -> str:
    """Sérialise le transcript visible en Markdown sans appel LLM ni persistance.

    Le rendu suit les segments actifs dans leur ordre chronologique et conserve
    exactement le texte d'affichage déjà exposé par l'API transcript.
    """
    from .api_domain import transcript_segments

    session = get_session(cfg.storage.database_path, session_id)
    if not session:
        raise KeyError("session")
    items = transcript_segments(cfg.storage.database_path, session_id, include_duplicates=False)
    if items is None:
        raise KeyError("session")
    visible = [item for item in items if str(item.get("text") or "").strip()]
    if not visible:
        raise ValueError("empty_transcript")

    title = str(session.get("title") or f"Session {session_id}").replace("\r", " ").replace("\n", " ").strip()
    lines = [f"# {title}", "", f"- Session : `{session_id}`"]
    if session.get("started_at"):
        lines.append(f"- Début : {session['started_at']}")
    if session.get("ended_at"):
        lines.append(f"- Fin : {session['ended_at']}")
    if session.get("origin"):
        lines.append(f"- Origine : `{session['origin']}`")
    lines.extend(["", "## Transcription", ""])

    for item in visible:
        speaker = str(item.get("speaker_display") or item.get("speaker_cluster") or item.get("speaker_raw") or "Interlocuteur").strip()
        text = str(item.get("text") or "").strip()
        if timestamps:
            lines.append(f"### {_elapsed_hms(int(item.get('started_at_ms') or 0))} — {speaker}")
        else:
            lines.append(f"### {speaker}")
        lines.extend(["", text, ""])

    return "\n".join(lines).rstrip() + "\n"

def _document_prompt(cfg: AppConfig, mode: str, custom_prompt: str | None = None) -> str:
    if mode not in {"conversation", "summary"}:
        raise ValueError("invalid_document_mode")
    configured = cfg.documents.conversation_prompt if mode == "conversation" else cfg.documents.summary_prompt
    fallback = DEFAULT_CONVERSATION_PROMPT if mode == "conversation" else DEFAULT_SUMMARY_PROMPT
    return (custom_prompt or configured or fallback).strip()


def document_request_snapshot(
    cfg: AppConfig,
    session_id: int,
    *,
    mode: str,
    custom_prompt: str | None = None,
    batch_transcription_id: str | None = None,
) -> dict[str, Any]:
    """Capture localement l'entrée d'un job documentaire sans contacter le LLM.

    Le transcript et le contexte des pièces jointes sont persistés dans le job :
    un clic accepté reste donc exécutable après redémarrage, même si la session
    évolue ou si le provider est indisponible au moment de la demande.
    """
    if mode not in {"conversation", "summary"}:
        raise ValueError("invalid_document_mode")
    session = get_session(cfg.storage.database_path, session_id)
    if not session:
        raise KeyError("session")

    if batch_transcription_id:
        batch = get_batch_transcription(cfg.storage.database_path, str(batch_transcription_id))
        if not batch or int(batch.get("session_id") or 0) != int(session_id):
            raise KeyError("batch_transcription")
        if str(batch.get("state") or "") != "completed":
            raise ValueError("batch_not_completed")
        cleanup_state = str(batch.get("cleanup_state") or "disabled")
        if cleanup_state == "completed":
            transcript = str(batch.get("markdown") or "").strip()
        elif cleanup_state in {"disabled", "failed"}:
            # Un cleanup explicitement désactivé ou arrivé en échec terminal ne
            # doit pas empêcher à vie les documents post-batch : on repart du brut.
            transcript = str(batch.get("raw_markdown") or batch.get("markdown") or "").strip()
        else:
            raise ValueError("batch_cleanup_pending")
        if not transcript:
            raise ValueError("empty_transcript")
    else:
        transcript = _transcript_markdown_source(cfg, session_id)

    attachment_ids, attachment_context = enabled_attachment_context(
        cfg.storage.database_path,
        session_id,
        max_chars=max(1000, int(cfg.attachments.llm_context_chars)),
    )
    prompt = _document_prompt(cfg, mode, custom_prompt)
    provider_hint = cfg.documents.provider or cfg.refinement.provider
    model_hint = cfg.documents.model or "auto"
    source_material = transcript + "\n\n" + attachment_context
    source_hash = hashlib.sha256(
        (mode + "\0" + provider_hint + "\0" + model_hint + "\0" + prompt + "\0" + source_material).encode("utf-8")
    ).hexdigest()
    return {
        "session": session,
        "transcript": transcript,
        "attachment_ids": attachment_ids,
        "attachment_context": attachment_context,
        "prompt": prompt,
        "source_hash": source_hash,
        "batch_transcription_id": batch_transcription_id,
    }


def generate_session_document_from_snapshot(
    cfg: AppConfig,
    session_id: int,
    *,
    mode: str,
    transcript: str,
    attachment_ids: list[int],
    attachment_context: str,
    prompt: str,
    source_hash: str,
    force: bool = False,
) -> dict[str, Any]:
    """Exécute l'appel LLM à partir d'un snapshot déjà persisté."""
    if mode not in {"conversation", "summary"}:
        raise ValueError("invalid_document_mode")
    session = get_session(cfg.storage.database_path, session_id)
    if not session:
        raise KeyError("session")
    if not force:
        for item in list_session_documents(cfg.storage.database_path, session_id):
            if item.get("mode") == mode and item.get("source_hash") == source_hash:
                doc = get_session_document(cfg.storage.database_path, int(item["id"])) or item
                doc["reused"] = True
                return doc

    provider_name, model = _resolve_model(cfg)
    messages = [
        {"role": "system", "content": prompt},
        {
            "role": "user",
            "content": (
                f"Session: {session.get('title') or session_id}\n\n"
                f"TRANSCRIPT:\n{transcript}\n\n"
                f"PIECES JOINTES (contexte auxiliaire):\n{attachment_context or '(aucune)'}"
            ),
        },
    ]
    payload = provider_client(cfg, provider_name).chat_completion(
        model=model,
        messages=messages,
        temperature=float(cfg.documents.temperature),
        max_completion_tokens=int(cfg.documents.max_completion_tokens),
    )
    finish = chat_finish_reason(payload)
    if finish == "length":
        raise RuntimeError("document_generation_truncated")
    markdown = chat_text(payload).strip()
    if not markdown:
        raise RuntimeError("empty_document_generation")
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    doc = save_session_document(
        cfg.storage.database_path,
        session_id=session_id,
        mode=mode,
        markdown=markdown,
        provider_name=provider_name,
        model=model,
        prompt_text=prompt,
        prompt_hash=prompt_hash,
        source_hash=source_hash,
        attachment_ids=attachment_ids,
        reuse_existing=not force,
    )
    doc["attachment_ids"] = attachment_ids
    doc.pop("attachment_ids_json", None)
    doc["reused"] = False
    try:
        doc["externalization"] = externalize_markdown(cfg, session_id, document_type=mode, markdown=markdown)
    except (OSError, ValueError) as exc:
        doc["externalization"] = {
            "enabled": bool(cfg.documents.export.enabled),
            "written": False,
            "path": None,
            "error": str(exc),
        }
    return doc


def generate_session_document(
    cfg: AppConfig,
    session_id: int,
    *,
    mode: str,
    custom_prompt: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Chemin synchrone conservé pour CLI/tests internes.

    L'API utilisateur v1.29 utilise désormais document_generation_jobs.
    """
    snapshot = document_request_snapshot(cfg, session_id, mode=mode, custom_prompt=custom_prompt)
    return generate_session_document_from_snapshot(
        cfg,
        session_id,
        mode=mode,
        transcript=str(snapshot["transcript"]),
        attachment_ids=list(snapshot["attachment_ids"]),
        attachment_context=str(snapshot["attachment_context"]),
        prompt=str(snapshot["prompt"]),
        source_hash=str(snapshot["source_hash"]),
        force=force,
    )
