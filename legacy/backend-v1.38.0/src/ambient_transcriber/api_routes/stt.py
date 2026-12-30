from __future__ import annotations

from typing import Any

from ..control import read_status
from ..diarization import diarization_backend_catalog, normalized_diarization_backend_id
from ..storage import (
    queue_stats, get_stt_mode, get_provider_block, clear_provider_block, set_stt_mode,
    speech_backlog_status, hallucination_guard_stats, stt_routing_stats,
)
from ..stt_backends import stt_backend_catalog
from ..stt_comparison import configured_stt_targets
from ..stt_selection import set_stt_profile, stt_model_catalog, stt_selection_status
from .base import ApiResponse, api_error, query_int


def dispatch(app: Any, method: str, path: str, qs: dict[str, list[str]], body: Any, max_page: int) -> ApiResponse | None:
    cfg = app.cfg
    db = cfg.storage.database_path
    if path == "/api/v1/stt/hallucination-guard" and method == "GET":
        try:
            session_id = None
            if qs.get("session_id", [None])[0] not in {None, ""}:
                session_id = query_int(qs, "session_id", 0, minimum=1)
            limit = query_int(qs, "limit", 20, minimum=0, maximum=max_page)
        except ValueError as exc:
            return api_error("invalid_query", str(exc))
        guard = cfg.speech.hallucination_guard
        stats = hallucination_guard_stats(db, session_id=session_id, limit=limit)
        return ApiResponse(body={
            "enabled": bool(guard.enabled),
            "mode": "known-pattern-plus-weak-signal" if bool(guard.require_weak_signal) else "known-pattern",
            "drop_non_lexical": bool(guard.drop_non_lexical),
            "thresholds": {
                "max_avg_word_probability": float(guard.max_avg_word_probability),
                "min_no_speech_probability": float(guard.min_no_speech_probability),
                "max_avg_logprob": float(guard.max_avg_logprob),
                "max_speech_ratio": float(guard.max_speech_ratio),
            },
            **stats,
        })
    if path == "/api/v1/stt/routing/stats" and method == "GET":
        try:
            session_id = None
            if qs.get("session_id", [None])[0] not in {None, ""}:
                session_id = query_int(qs, "session_id", 0, minimum=1)
            limit = query_int(qs, "limit", 20, minimum=0, maximum=max_page)
        except ValueError as exc:
            return api_error("invalid_query", str(exc))
        stats = stt_routing_stats(db, session_id=session_id, limit=limit)
        stats["mode"] = str(cfg.speech.routing.mode or "fixed")
        stats["overflow_provider"] = str(cfg.speech.routing.overflow_provider or cfg.speech.provider or "main")
        return ApiResponse(body=stats)
    if path == "/api/v1/stt/routing" and method == "GET":
        runtime = app.route_dependency("read_status")(cfg)
        snap = runtime.get("stt_routing") if isinstance(runtime, dict) else None
        if not isinstance(snap, dict):
            r = cfg.speech.routing
            snap = {
                "mode": str(r.mode or "fixed"),
                "active_route": "local" if cfg.speech.backend != "provider" else "provider",
                "thresholds": {
                    "offload_after_audio_seconds": float(r.offload_after_audio_seconds),
                    "offload_after_oldest_seconds": float(r.offload_after_oldest_seconds),
                    "recover_below_audio_seconds": float(r.recover_below_audio_seconds),
                },
                "backlog": speech_backlog_status(db),
            }
        return ApiResponse(body=snap)
    if path == "/api/v1/stt" and method == "GET":
        return ApiResponse(body=stt_selection_status(cfg, app.route_dependency("read_status")(cfg)))
    if path == "/api/v1/stt/models" and method == "GET":
        return ApiResponse(body=stt_model_catalog(cfg))
    if path == "/api/v1/stt" and method == "PATCH":
        if not isinstance(body, dict):
            return api_error("invalid_stt_selection", "Corps JSON requis")
        scope = str(body.get("scope") or "live")
        model_id = str(body.get("model_id") or "")
        try:
            return ApiResponse(body=set_stt_profile(cfg, scope=scope, model_id=model_id, persist=True))
        except ValueError as exc:
            code = str(exc).split(":", 1)[0] or "invalid_stt_selection"
            return api_error(code, str(exc), status=409 if code == "stt_model_not_available" else 400)
    if path == "/api/v1/stt/backends" and method == "GET":
        return ApiResponse(body=stt_backend_catalog(cfg, probe_selected=True))
    if path == "/api/v1/stt/comparison-targets" and method == "GET":
        return ApiResponse(body={"items": configured_stt_targets(cfg)})
    if path == "/api/v1/stt/status" and method == "GET":
        runtime = app.route_dependency("read_status")(cfg)
        runtime_queue = runtime.get("queue") if isinstance(runtime, dict) else None
        return ApiResponse(body={
            "stt_mode": str(runtime.get("stt_mode") or get_stt_mode(db)),
            "backend": str(cfg.speech.backend or "provider"),
            "backend_status": runtime.get("stt_backend") if isinstance(runtime, dict) else None,
            "provider_block": get_provider_block(db, cfg.speech.provider) if cfg.speech.backend == "provider" else None,
            "queue": runtime_queue if isinstance(runtime_queue, dict) else app.route_dependency("queue_stats")(db),
            "selection": stt_selection_status(cfg, runtime),
        })
    if path == "/api/v1/diarization/backends" and method == "GET":
        return ApiResponse(body=diarization_backend_catalog(cfg, probe_selected=True))
    if path == "/api/v1/diarization/status" and method == "GET":
        runtime = app.route_dependency("read_status")(cfg)
        return ApiResponse(body={
            "backend": normalized_diarization_backend_id(cfg.speaker.diarization.backend),
            "required": bool(cfg.speaker.diarization.required),
            "backend_status": runtime.get("diarization_backend") if isinstance(runtime, dict) else None,
        })
    if path == "/api/v1/stt/pause" and method == "POST":
        return ApiResponse(body=set_stt_mode(db, "record-only"))
    if path == "/api/v1/stt/resume" and method == "POST":
        force_provider = bool(body.get("force_provider", False)) if isinstance(body, dict) else False
        cleared = clear_provider_block(db, cfg.speech.provider) if force_provider else False
        result = set_stt_mode(db, "active")
        result["provider_block_cleared"] = cleared
        return ApiResponse(body=result)
    return None
