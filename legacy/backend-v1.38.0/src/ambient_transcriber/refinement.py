from __future__ import annotations

import hashlib
import json
import re
import time
import logging
from dataclasses import dataclass
from typing import Any

from .config import AppConfig
from .providers import ProviderError, chat_finish_reason, chat_text, find_text_models, list_models, provider_client
from .storage import get_meta, get_session, set_meta, set_refined_text
from .observability import logger, log_event

LOG = logger("refinement")

PROMPT_VERSION = "refine-fr-v2"
SYSTEM_PROMPT = """Tu raffines une transcription automatique en français.
Règles impératives :
- corrige seulement ponctuation, casse, segmentation et erreurs acoustiques évidentes ;
- n'ajoute aucune information absente ;
- préserve strictement les nombres, dates, négations et noms propres si la correction n'est pas certaine ;
- ne résume pas ;
- conserve un élément par segment reçu et son id exact ;
- le champ text doit rester une transcription fidèle, pas un résumé.
"""


class RefinementTruncated(ValueError):
    def __init__(self, finish_reason: str) -> None:
        self.finish_reason = finish_reason
        super().__init__(f"Réponse de raffinement tronquée (finish_reason={finish_reason})")


class RefinementBudgetExhausted(RuntimeError):
    def __init__(self, max_calls: int, partial: list[tuple[int, str]] | None = None) -> None:
        self.max_calls = max_calls
        self.partial = list(partial or [])
        super().__init__(f"Budget de raffinement épuisé ({max_calls} appels provider)")


@dataclass
class CallBudget:
    max_calls: int
    calls: int = 0
    retries: int = 0
    truncated_batches: int = 0
    adaptive_splits: int = 0
    max_split_depth: int = 0

    def consume(self, *, retry: bool = False) -> None:
        if self.calls >= self.max_calls:
            raise RefinementBudgetExhausted(self.max_calls)
        self.calls += 1
        if retry:
            self.retries += 1


def _pick_model(cfg: AppConfig) -> str:
    if cfg.refinement.model and cfg.refinement.model != "auto":
        return cfg.refinement.model
    models = find_text_models(list_models(cfg, cfg.refinement.provider))
    if not models:
        raise RuntimeError("Aucun modèle text-generation disponible sur le provider texte")
    generalists: list[dict[str, Any]] = []
    for item in models:
        haystack = json.dumps(item, ensure_ascii=False).lower()
        if "openweight-code" not in haystack and "coder" not in haystack:
            generalists.append(item)
    selected = generalists[0] if generalists else models[0]
    return str(selected["id"])


def _schema() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "ambient_transcription_refinement",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {"segments": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"id": {"type": "integer"}, "text": {"type": "string", "minLength": 1}},
                    "required": ["id", "text"], "additionalProperties": False,
                }}},
                "required": ["segments"], "additionalProperties": False,
            },
        },
    }


def _parse_json(text: str) -> dict[str, Any]:
    stripped = text.strip()
    stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.I)
    stripped = re.sub(r"\s*```$", "", stripped)
    payload = json.loads(stripped)
    if not isinstance(payload, dict):
        raise ValueError("Réponse de raffinement non objet")
    return payload


def _validate(payload: dict[str, Any], expected_ids: set[int]) -> list[tuple[int, str]]:
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        raise ValueError("Réponse de raffinement sans tableau segments")
    output: list[tuple[int, str]] = []
    seen: set[int] = set()
    for item in raw_segments:
        if not isinstance(item, dict):
            raise ValueError("Élément de raffinement non objet")
        try:
            segment_id = int(item["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("ID de segment de raffinement invalide") from exc
        text = item.get("text")
        if segment_id not in expected_ids or segment_id in seen:
            raise ValueError(f"ID de segment inattendu/dupliqué: {segment_id}")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Texte de raffinement vide pour le segment {segment_id}")
        seen.add(segment_id); output.append((segment_id, text.strip()))
    if seen != expected_ids:
        raise ValueError(f"Réponse de raffinement incomplète (missing={sorted(expected_ids-seen)})")
    return output


def _completion(client: Any, cfg: AppConfig, model: str, rows: list[dict[str, Any]], *, mode: str) -> Any:
    response_format = _schema() if mode == "json_schema" else ({"type": "json_object"} if mode == "json_object" else None)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + '\nRéponds uniquement avec un objet JSON {"segments":[{"id":123,"text":"..."}]}.'},
        {"role": "user", "content": json.dumps({"segments": rows}, ensure_ascii=False)},
    ]
    return client.chat_completion(model=model, messages=messages, temperature=cfg.refinement.temperature,
                                  max_completion_tokens=cfg.refinement.max_completion_tokens, response_format=response_format)


def _capability_key(cfg: AppConfig, model: str) -> str:
    return f"refinement.response_format:{cfg.refinement.provider}:{model}"


def _mode_order(cfg: AppConfig, model: str) -> list[str]:
    if not cfg.refinement.structured_output:
        return ["prompt"]
    cached = get_meta(cfg.storage.database_path, _capability_key(cfg, model)) if cfg.provider(cfg.refinement.provider).base_url.strip() else None
    base = ["json_schema", "json_object", "prompt"]
    if cached in set(base):
        return [cached] + [m for m in base if m != cached]
    return base


def _row_chars(rows: list[dict[str, Any]]) -> int:
    return sum(len(str(r.get("text") or "")) + len(str(r.get("speaker") or "")) + 32 for r in rows)


def _estimated_output_tokens(rows: list[dict[str, Any]]) -> int:
    # Heuristique volontairement prudente : français + JSON + IDs.
    return max(64, round(_row_chars(rows) / 2.8) + 24 * len(rows) + 80)


def _single_attempt(client: Any, cfg: AppConfig, model: str, rows: list[dict[str, Any]], budget: CallBudget,
                    *, retry: bool = False, depth: int = 0) -> tuple[list[tuple[int, str]], str]:
    expected = {int(row["id"]) for row in rows}
    last_error: Exception | None = None
    modes = _mode_order(cfg, model)
    for mode in modes:
        call_no = budget.calls + 1
        budget.consume(retry=retry)
        chars = _row_chars(rows)
        est_tokens = _estimated_output_tokens(rows)
        started = time.monotonic()
        log_event(LOG, logging.INFO, "refinement-call-started", call_no=call_no, depth=depth,
                  segment_count=len(rows), input_chars=chars, estimated_output_tokens=est_tokens,
                  max_completion_tokens=cfg.refinement.max_completion_tokens, mode=mode, retry=retry, model=model)
        try:
            response = _completion(client, cfg, model, rows, mode=mode)
        except ProviderError as exc:
            latency_ms = round((time.monotonic() - started) * 1000)
            log_event(LOG, logging.ERROR, "refinement-provider-error", call_no=call_no, depth=depth,
                      segment_count=len(rows), input_chars=chars, latency_ms=latency_ms,
                      kind=exc.kind, status_code=exc.status_code, error=str(exc), mode=mode)
            last_error = exc
            if len(modes) > 1 and mode != "prompt" and exc.status_code in {400, 404, 415, 422}:
                continue
            raise
        latency_ms = round((time.monotonic() - started) * 1000)
        finish_reason = chat_finish_reason(response)
        if finish_reason in {"length", "max_tokens"}:
            log_event(LOG, logging.INFO, "refinement-call-completed", call_no=call_no, depth=depth,
                      segment_count=len(rows), input_chars=chars, response_chars=0,
                      latency_ms=latency_ms, finish_reason=finish_reason, mode=mode)
            budget.truncated_batches += 1
            raise RefinementTruncated(str(finish_reason))
        text = chat_text(response)
        log_event(LOG, logging.INFO, "refinement-call-completed", call_no=call_no, depth=depth,
                  segment_count=len(rows), input_chars=chars, response_chars=len(text or ""),
                  latency_ms=latency_ms, finish_reason=finish_reason, mode=mode)
        try:
            parsed = _validate(_parse_json(text), expected)
            if cfg.provider(cfg.refinement.provider).base_url.strip():
                set_meta(cfg.storage.database_path, _capability_key(cfg, model), mode)
            return parsed, mode
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            log_event(LOG, logging.WARNING, "refinement-invalid-json", call_no=call_no, depth=depth,
                      segment_count=len(rows), input_chars=chars, response_chars=len(text or ""), error=str(exc))
            # L'endpoint a accepté le mode ; ne pas brûler le quota en changeant de format.
            break
    raise ValueError(f"Raffinement JSON invalide: {last_error}")


def _split_weighted(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Coupe près de la moitié des caractères, pas de la moitié des segments."""
    if len(rows) <= 1:
        return rows, []
    weights = [max(1, len(str(r.get("text") or "")) + len(str(r.get("speaker") or "")) + 32) for r in rows]
    target = sum(weights) / 2.0
    acc = 0
    cut = 1
    for i, weight in enumerate(weights[:-1], start=1):
        acc += weight
        cut = i
        if acc >= target:
            break
    cut = min(max(1, cut), len(rows)-1)
    return rows[:cut], rows[cut:]


def _refine_batch(
    client: Any,
    cfg: AppConfig,
    model: str,
    rows: list[dict[str, Any]],
    budget: CallBudget,
    *,
    retry: bool = False,
    depth: int = 0,
) -> list[tuple[int, str]]:
    try:
        result, _ = _single_attempt(client, cfg, model, rows, budget, retry=retry, depth=depth)
        return result
    except RefinementBudgetExhausted:
        raise
    except (RefinementTruncated, ValueError, json.JSONDecodeError) as exc:
        if isinstance(exc, RefinementTruncated):
            split_allowed = True
        else:
            split_allowed = bool(cfg.refinement.retry_split_on_invalid_json)
        if not split_allowed or len(rows) <= 1:
            raise
        # V1.9 : la profondeur n'est plus un motif d'échec. max_retry_calls reste
        # une préférence historique observable ; le budget global est le garde-fou.
        budget.adaptive_splits += 1
        budget.max_split_depth = max(budget.max_split_depth, depth + 1)
        left, right = _split_weighted(rows)
        log_event(LOG, logging.WARNING, "refinement-adaptive-split", depth=depth+1,
                  segment_count=len(rows), input_chars=_row_chars(rows), left_segments=len(left),
                  right_segments=len(right), reason=type(exc).__name__, configured_soft_depth=cfg.refinement.max_retry_calls)
        out: list[tuple[int, str]] = []
        for half in (left, right):
            if not half:
                continue
            try:
                out.extend(_refine_batch(client, cfg, model, half, budget, retry=True, depth=depth + 1))
            except RefinementBudgetExhausted as exhausted:
                exhausted.partial = out + exhausted.partial
                raise
        return out


def _source_hash(segment: dict[str, Any], model: str) -> str:
    payload = {
        "prompt": PROMPT_VERSION,
        "model": model,
        "speaker": segment.get("speaker_display") or segment.get("speaker_cluster") or segment.get("session_speaker"),
        "text": segment.get("final_text") or segment.get("raw_text") or "",
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _batches(rows: list[dict[str, Any]], cfg: AppConfig) -> list[list[dict[str, Any]]]:
    max_segments = max(1, int(cfg.refinement.batch_segments))
    configured_chars = max(1000, int(cfg.refinement.batch_max_chars))
    # Dimensionner l'entrée selon la place disponible en sortie. Cela évite de
    # découvrir par finish_reason=length qu'un batch 9000 chars était trop ambitieux.
    output_based_chars = max(1200, int(max(256, cfg.refinement.max_completion_tokens) * 2.5))
    max_chars = min(configured_chars, output_based_chars)
    batches: list[list[dict[str, Any]]] = []; current: list[dict[str, Any]] = []; chars = 0
    for row in rows:
        size = len(str(row.get("text") or "")) + len(str(row.get("speaker") or "")) + 32
        if current and (len(current) >= max_segments or chars + size > max_chars):
            batches.append(current); current = []; chars = 0
        current.append(row); chars += size
    if current:
        batches.append(current)
    return batches


def refine_session(cfg: AppConfig, session_id: int, *, force: bool = False) -> dict[str, Any]:
    session = get_session(cfg.storage.database_path, session_id)
    if not session:
        raise ValueError(f"Session {session_id} introuvable")
    visible = [s for s in session["segments"] if not s.get("is_duplicate") and not s.get("is_superseded") and (s.get("final_text") or s.get("raw_text"))]
    if not visible:
        return {"ok": True, "session_id": session_id, "eligible": 0, "already_current": 0, "updated": 0, "provider_calls": 0}
    model = _pick_model(cfg)
    eligible: list[dict[str, Any]] = []
    hashes: dict[int, str] = {}
    already = 0
    for s in visible:
        h = _source_hash(s, model); hashes[int(s["id"])] = h
        if not force and s.get("refined_text") and s.get("refinement_hash") == h:
            already += 1; continue
        eligible.append(s)
    if not eligible:
        return {"ok": True, "session_id": session_id, "eligible": 0, "already_current": already, "updated": 0,
                "model": model, "batches": 0, "provider_calls": 0, "retries": 0}

    rows = [{"id": int(s["id"]), "speaker": s.get("speaker_display") or s.get("speaker_cluster") or s.get("session_speaker"),
             "text": s.get("final_text") or s.get("raw_text")} for s in eligible]
    batches = _batches(rows, cfg)
    budget = CallBudget(max_calls=max(1, int(cfg.refinement.max_provider_calls_per_run)))
    client = provider_client(cfg, cfg.refinement.provider)
    updated = 0
    budget_exhausted = False
    completed_batches = 0
    for chunk in batches:
        try:
            refined = _refine_batch(client, cfg, model, chunk, budget)
            completed_batches += 1
        except RefinementBudgetExhausted as exhausted:
            refined = exhausted.partial
            budget_exhausted = True
            log_event(LOG, logging.WARNING, "refinement-budget-exhausted", session_id=session_id,
                      provider_calls=budget.calls, max_calls=budget.max_calls, partial_segments=len(refined), updated=updated)
        for segment_id, text in refined:
            set_refined_text(cfg.storage.database_path, segment_id, text, refinement_hash=hashes[segment_id], model=model, prompt_version=PROMPT_VERSION)
            updated += 1
        if budget_exhausted:
            break
    result = {"ok": not budget_exhausted, "complete": not budget_exhausted, "budget_exhausted": budget_exhausted,
            "session_id": session_id, "eligible": len(eligible), "already_current": already, "updated": updated,
            "remaining": max(0, len(eligible)-updated), "model": model, "batches": len(batches),
            "completed_batches": completed_batches, "provider_calls": budget.calls, "max_provider_calls": budget.max_calls,
            "retries": budget.retries, "truncated_batches": budget.truncated_batches, "adaptive_splits": budget.adaptive_splits,
            "max_split_depth": budget.max_split_depth, "prompt_version": PROMPT_VERSION, "force": force}
    log_event(LOG, logging.INFO, "refinement-run-completed", **result)
    return result
