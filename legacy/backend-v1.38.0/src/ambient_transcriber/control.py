from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .config import AppConfig
from .util import atomic_json_write, json_read, now_iso

_RECORDING_SETTING = "recording_enabled"
_MISSING = "__ambient_missing__"


def control_path(cfg: AppConfig) -> Path:
    return cfg.audio.temp_root / "control.json"


def status_path(cfg: AppConfig) -> Path:
    return cfg.audio.temp_root / "status.json"


def _write_control_mirror(cfg: AppConfig, recording_enabled: bool) -> dict[str, Any]:
    payload = {"paused": not bool(recording_enabled), "updated_at": now_iso()}
    atomic_json_write(control_path(cfg), payload)
    return payload


def _persist_recording_enabled(cfg: AppConfig, enabled: bool) -> None:
    from .storage import set_runtime_setting

    set_runtime_setting(cfg.storage.database_path, _RECORDING_SETTING, bool(enabled))


def restore_capture_runtime_state(cfg: AppConfig) -> dict[str, Any]:
    """Restore durable Record state into the low-latency control mirror.

    SQLite is the durable authority across service restarts/reboots. control.json
    stays the cheap hot-path mirror read by capture workers several times/second.
    On first upgrade, an existing explicit control.json value is migrated once.
    """
    from .storage import get_runtime_setting, set_runtime_setting

    stored = get_runtime_setting(cfg.storage.database_path, _RECORDING_SETTING, _MISSING)
    if isinstance(stored, bool):
        enabled = stored
        source = "runtime_settings"
    else:
        existing = json_read(control_path(cfg), None)
        if isinstance(existing, dict) and "paused" in existing:
            enabled = not bool(existing.get("paused"))
            source = "control_migration"
        else:
            enabled = not bool(cfg.daemon.pause_on_start)
            source = "configured_default"
        set_runtime_setting(cfg.storage.database_path, _RECORDING_SETTING, enabled)
    _write_control_mirror(cfg, enabled)
    state = capture_state(cfg, prefer_persistent=False)
    state["restored_from"] = source
    return state


def set_paused(cfg: AppConfig, paused: bool) -> dict[str, Any]:
    enabled = not bool(paused)
    _persist_recording_enabled(cfg, enabled)
    return _write_control_mirror(cfg, enabled)


def is_paused(cfg: AppConfig) -> bool:
    payload = json_read(control_path(cfg), {}) or {}
    return bool(payload.get("paused", cfg.daemon.pause_on_start))


def read_status(cfg: AppConfig) -> dict[str, Any]:
    payload = json_read(status_path(cfg), {"running": False, "paused": is_paused(cfg)}) or {}
    if payload.get("running") and payload.get("pid"):
        try:
            os.kill(int(payload["pid"]), 0)
        except (ProcessLookupError, ValueError, TypeError):
            payload["running"] = False
            payload["stale_status"] = True
        except PermissionError:
            pass
    return payload


def _durable_recording_enabled(cfg: AppConfig) -> bool | None:
    from .storage import get_runtime_setting

    value = get_runtime_setting(cfg.storage.database_path, _RECORDING_SETTING, _MISSING)
    return value if isinstance(value, bool) else None


def capture_state(cfg: AppConfig, *, prefer_persistent: bool = True) -> dict[str, Any]:
    """État explicite Record / préférence STT live.

    Les deux intentions utilisateur sont durables dans SQLite. `control.json`
    n'est qu'un miroir hot-path de `recording_enabled` pour éviter une requête
    SQLite dans la boucle de capture.
    """
    from .storage import get_stt_mode

    persisted = _durable_recording_enabled(cfg) if prefer_persistent else None
    recording_enabled = persisted if persisted is not None else not is_paused(cfg)
    if prefer_persistent:
        mirror = not is_paused(cfg)
        if mirror != recording_enabled:
            _write_control_mirror(cfg, recording_enabled)
    live_preference = get_stt_mode(cfg.storage.database_path) == "active"
    return {
        "recording_enabled": bool(recording_enabled),
        "live_transcription_preference": live_preference,
        "live_transcription_active": bool(recording_enabled and live_preference),
    }


def set_recording_enabled(cfg: AppConfig, enabled: bool) -> dict[str, Any]:
    set_paused(cfg, not bool(enabled))
    out = capture_state(cfg)
    out["updated_at"] = now_iso()
    return out


def set_live_transcription_preference(cfg: AppConfig, enabled: bool) -> dict[str, Any]:
    from .storage import set_stt_mode

    set_stt_mode(cfg.storage.database_path, "active" if bool(enabled) else "record-only")
    out = capture_state(cfg)
    out["updated_at"] = now_iso()
    return out
