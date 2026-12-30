from __future__ import annotations

from typing import Any

from .. import __version__
from ..api_version import API_VERSION
from ..control import read_status, set_paused, capture_state, set_recording_enabled, set_live_transcription_preference
from ..data_migration import storage_status
from ..provider_quotas import provider_quota_status
from ..retention import retention_global_status
from ..storage import (
    queue_stats, get_stt_mode, get_provider_block, global_metrics,
    set_capture_source_preferences,
)
from ..streams import targets_snapshot, capture_source_inventory
from ..diarization import normalized_diarization_backend_id
from .base import ApiResponse, api_error


def dispatch(app: Any, method: str, path: str, qs: dict[str, list[str]], body: Any, max_page: int) -> ApiResponse | None:
    cfg = app.cfg
    db = cfg.storage.database_path
    if path == "/api/v1/health" and method == "GET":
        status = app.route_dependency("read_status")(cfg)
        runtime_queue = status.get("queue") if isinstance(status, dict) else None
        runtime_retention = status.get("audio_retention") if isinstance(status, dict) else None
        return ApiResponse(body={
            "ok": True,
            "api_version": API_VERSION,
            "backend_version": __version__,
            "daemon_running": bool(status.get("running")),
            "paused": bool(status.get("paused")),
            "stt_mode": str(status.get("stt_mode") or get_stt_mode(db)),
            "stt_backend": str(cfg.speech.backend or "provider"),
            "stt_backend_status": (status.get("stt_backend") if isinstance(status, dict) else None),
            "diarization_backend": normalized_diarization_backend_id(cfg.speaker.diarization.backend),
            "diarization_backend_status": (status.get("diarization_backend") if isinstance(status, dict) else None),
            "provider_block": get_provider_block(db, cfg.speech.provider) if cfg.speech.backend == "provider" else None,
            "provider_network_route": ((status.get("provider") or {}).get("network_route") if isinstance(status, dict) and cfg.speech.backend == "provider" else None),
            "audio_retention": runtime_retention if isinstance(runtime_retention, dict) else retention_global_status(cfg),
            "queue": runtime_queue if isinstance(runtime_queue, dict) else app.route_dependency("queue_stats")(db),
        })
    if path == "/api/v1/status" and method == "GET":
        runtime = app.route_dependency("read_status")(cfg)
        runtime_queue = runtime.get("queue") if isinstance(runtime, dict) else None
        return ApiResponse(body={"runtime": runtime, "queue": runtime_queue if isinstance(runtime_queue, dict) else app.route_dependency("queue_stats")(db)})
    if path == "/api/v1/capture-sources" and method == "GET":
        try:
            snapshot = app.route_dependency("targets_snapshot")(cfg)
            return ApiResponse(body={
                "items": snapshot.get("sources", app.route_dependency("capture_source_inventory")(cfg)),
                "active_targets": snapshot.get("targets", []),
            })
        except Exception as exc:  # resilience boundary: PipeWire inventory can fail independently
            return api_error("capture_source_inventory_failed", str(exc), status=503)
    if path == "/api/v1/capture-sources/preferences" and method in {"PATCH", "PUT"}:
        if not isinstance(body, dict) or not isinstance(body.get("preferences"), list):
            return api_error("invalid_capture_source_preferences", "preferences doit être une liste")
        try:
            prefs = set_capture_source_preferences(db, body["preferences"])
            return ApiResponse(body={"preferences": prefs, "items": app.route_dependency("capture_source_inventory")(cfg)})
        except ValueError as exc:
            return api_error(str(exc), str(exc))
    if path == "/api/v1/control/pause" and method == "POST":
        return ApiResponse(body=set_paused(cfg, True))
    if path == "/api/v1/control/resume" and method == "POST":
        return ApiResponse(body=set_paused(cfg, False))
    if path == "/api/v1/capture/state" and method == "GET":
        return ApiResponse(body=capture_state(cfg))
    if path == "/api/v1/capture/state" and method == "PATCH":
        if not isinstance(body, dict):
            return api_error("invalid_capture_state", "Corps JSON requis")
        if "recording_enabled" not in body and "live_transcription_preference" not in body:
            return api_error("invalid_capture_state", "recording_enabled ou live_transcription_preference est requis")
        if "recording_enabled" in body:
            set_recording_enabled(cfg, bool(body["recording_enabled"]))
        if "live_transcription_preference" in body:
            set_live_transcription_preference(cfg, bool(body["live_transcription_preference"]))
        return ApiResponse(body=capture_state(cfg))
    if path == "/api/v1/provider-quotas" and method == "GET":
        return ApiResponse(body=provider_quota_status(cfg))
    if path == "/api/v1/metrics" and method == "GET":
        metrics = global_metrics(db, temp_root=cfg.audio.temp_root)
        metrics["audio_retention"] = retention_global_status(cfg)
        return ApiResponse(body=metrics)
    if path == "/api/v1/audio-retention" and method == "GET":
        return ApiResponse(body=retention_global_status(cfg))
    if path == "/api/v1/storage" and method == "GET":
        return ApiResponse(body=storage_status(cfg))
    return None
