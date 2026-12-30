from __future__ import annotations

import copy
import importlib.util
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .config import AppConfig, default_config_path
from .util import now_iso
from .stt_comparison import configured_stt_targets

_VALID_SCOPES = {"live", "batch"}
_VALID_BACKENDS = {"provider", "local_whisper", "local_moss", "local_vosk"}


def _display_name(target: dict[str, Any]) -> str:
    target_id = str(target.get("id") or "STT")
    backend = str(target.get("backend") or "")
    model = str(target.get("model") or "").strip()
    if target.get("source") == "speech.models":
        return target_id.replace("_", " ").replace("-", " ").strip().title()
    if backend == "provider":
        provider = str(target.get("provider") or "provider")
        return f"{provider} · {model or 'STT'}"
    if backend == "local_whisper":
        return f"Whisper · {Path(model).name or model or 'local'}"
    if backend == "local_moss":
        return f"MOSS · {Path(model).name or model or 'local'}"
    if backend == "local_vosk":
        return f"Vosk · {Path(model).name or model or 'local'}"
    return target_id


def _model_equivalent(left: str, right: str) -> bool:
    a = str(left or "").strip()
    b = str(right or "").strip()
    if a == b:
        return True
    if not a or not b:
        return False
    # Les configs historiques pouvaient utiliser l'alias faster-whisper `small`
    # alors que [speech.models.*] référence son chemin local complet.
    return Path(a).name == Path(b).name


def _effective_batch_model(cfg: AppConfig) -> str:
    backend = str(cfg.batch.stt.backend or "local_whisper").strip().lower()
    if backend == "provider":
        return str(cfg.batch.stt.provider_model or cfg.batch.stt.model or "").strip()
    if backend == "local_whisper":
        return str(cfg.batch.stt.model or cfg.batch.stt.local_whisper.model or "").strip()
    if backend == "local_moss":
        return str(cfg.batch.stt.model or cfg.batch.stt.local_moss.model_path or cfg.batch.stt.local_moss.model or "").strip()
    if backend == "local_vosk":
        return str(cfg.batch.stt.model or cfg.batch.stt.local_vosk.model_path or "").strip()
    return str(cfg.batch.stt.model or "").strip()


def _matches_scope(cfg: AppConfig, target: dict[str, Any], scope: str) -> bool:
    backend = str(target.get("backend") or "").strip().lower()
    model = str(target.get("model") or "").strip()
    if scope == "live":
        if backend != str(cfg.speech.backend or "provider").strip().lower():
            return False
        if backend == "provider":
            active_model = str(cfg.speech.provider_model or cfg.speech.model or "").strip()
            return str(target.get("provider") or cfg.speech.provider) == str(cfg.speech.provider) and model == active_model
        if backend == "local_whisper":
            return _model_equivalent(model, str(cfg.speech.model or cfg.speech.local_whisper.model or "").strip())
        if backend == "local_moss":
            return model == str(cfg.speech.model or cfg.speech.local_moss.model_path or cfg.speech.local_moss.model or "").strip()
        if backend == "local_vosk":
            return _model_equivalent(model, str(cfg.speech.model or cfg.speech.local_vosk.model_path or "").strip())
        return False
    if scope == "batch":
        if backend != str(cfg.batch.stt.backend or "local_whisper").strip().lower():
            return False
        if backend == "provider" and str(target.get("provider") or cfg.batch.stt.provider) != str(cfg.batch.stt.provider):
            return False
        return _model_equivalent(model, _effective_batch_model(cfg))
    raise ValueError(f"invalid_stt_scope:{scope}")


def _availability(cfg: AppConfig, target: dict[str, Any]) -> dict[str, Any]:
    backend = str(target.get("backend") or "").strip().lower()
    model = str(target.get("model") or "").strip()
    if backend == "provider":
        provider = str(target.get("provider") or cfg.speech.provider)
        try:
            pcfg = cfg.provider(provider)
            configured = bool(str(pcfg.base_url or "").strip() and pcfg.api_key)
        except ValueError:
            configured = False
        return {"configured": configured, "available": None, "ready": None, "selectable": configured}
    if backend == "local_whisper":
        package = importlib.util.find_spec("faster_whisper") is not None
        model_path = Path(model).expanduser() if model else None
        path_like = bool(model and (model.startswith("/") or model.startswith(".") or "/" in model))
        model_available = bool(model_path and model_path.exists()) if path_like else True
        allow_download = bool(cfg.speech.local_whisper.allow_download)
        selectable = bool(package and model and (model_available or (not path_like and allow_download)))
        ready = selectable if path_like else (True if selectable and allow_download else None)
        return {"configured": bool(model), "available": bool(package and model_available), "ready": ready, "selectable": selectable}
    if backend == "local_moss":
        local = cfg.speech.local_moss
        runtime = str(local.runtime or "auto").strip().lower()
        cpp = runtime in {"moss-transcribe.cpp", "moss-transcribe-cpp", "cpp", "ggml"} or (runtime == "auto" and bool(str(local.model_path or "").strip()))
        if cpp:
            binary = str(local.binary or "moss-transcribe").strip()
            binary_ok = Path(binary).expanduser().is_file() if "/" in binary else shutil.which(binary) is not None
            candidate = Path(model).expanduser() if model.lower().endswith(".gguf") else Path(str(local.model_path or "")).expanduser()
            model_ok = candidate.is_file()
            selectable = bool(binary_ok and model_ok)
            return {"configured": bool(binary and str(candidate)), "available": selectable, "ready": selectable, "selectable": selectable}
        base = str(local.base_url or "").strip()
        return {"configured": bool(base), "available": None, "ready": None, "selectable": bool(base)}
    if backend == "local_vosk":
        package = importlib.util.find_spec("vosk") is not None
        raw_model = str(model or cfg.speech.local_vosk.model_path or "").strip()
        candidate = Path(raw_model).expanduser() if raw_model else None
        model_ok = bool(candidate and candidate.is_dir())
        selectable = bool(package and model_ok)
        return {"configured": bool(raw_model), "available": selectable, "ready": selectable, "selectable": selectable}
    return {"configured": False, "available": False, "ready": False, "selectable": False}


def stt_model_catalog(cfg: AppConfig) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for target in configured_stt_targets(cfg):
        item = dict(target)
        item["display_name"] = _display_name(item)
        item["scopes"] = ["live", "batch"]
        item.update(_availability(cfg, item))
        item["active"] = {
            "live": _matches_scope(cfg, item, "live"),
            "batch": _matches_scope(cfg, item, "batch"),
        }
        items.append(item)
    active = {
        "live": next((str(x["id"]) for x in items if x["active"]["live"]), None),
        "batch": next((str(x["id"]) for x in items if x["active"]["batch"]), None),
    }
    return {"active": active, "items": items}


def _runtime_batch_model(payload: dict[str, Any]) -> str:
    backend = str(payload.get("backend") or "").strip().lower()
    if backend == "provider":
        return str(payload.get("provider_model") or payload.get("model") or "").strip()
    if backend == "local_whisper":
        local = payload.get("local_whisper") if isinstance(payload.get("local_whisper"), dict) else {}
        return str(payload.get("model") or local.get("model") or "").strip()
    if backend == "local_moss":
        local = payload.get("local_moss") if isinstance(payload.get("local_moss"), dict) else {}
        return str(payload.get("model") or local.get("model_path") or local.get("model") or "").strip()
    if backend == "local_vosk":
        local = payload.get("local_vosk") if isinstance(payload.get("local_vosk"), dict) else {}
        return str(payload.get("model") or local.get("model_path") or "").strip()
    return str(payload.get("model") or "").strip()


def stt_selection_status(cfg: AppConfig, runtime: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog = stt_model_catalog(cfg)
    live_backend = str(cfg.speech.backend or "provider")
    live_model = (
        str(cfg.speech.provider_model or cfg.speech.model or "") if live_backend == "provider"
        else str(cfg.speech.model or cfg.speech.local_whisper.model or "") if live_backend == "local_whisper"
        else str(cfg.speech.model or cfg.speech.local_moss.model_path or cfg.speech.local_moss.model or "") if live_backend == "local_moss"
        else str(cfg.speech.model or cfg.speech.local_vosk.model_path or "") if live_backend == "local_vosk"
        else str(cfg.speech.model or "")
    )
    batch_backend = str(cfg.batch.stt.backend or "local_whisper")
    batch_model = _effective_batch_model(cfg)
    restart_required = False
    if isinstance(runtime, dict):
        live_runtime = runtime.get("stt_backend") if isinstance(runtime.get("stt_backend"), dict) else None
        if isinstance(live_runtime, dict) and live_runtime.get("id"):
            runtime_backend = str(live_runtime.get("id") or "")
            runtime_model = str(live_runtime.get("model") or "")
            if runtime_backend != live_backend or (runtime_model and not _model_equivalent(runtime_model, live_model)):
                restart_required = True
        batch_runtime = runtime.get("batch") if isinstance(runtime.get("batch"), dict) else None
        batch_stt_runtime = batch_runtime.get("stt") if isinstance(batch_runtime, dict) and isinstance(batch_runtime.get("stt"), dict) else None
        if isinstance(batch_stt_runtime, dict) and batch_stt_runtime.get("backend"):
            runtime_backend = str(batch_stt_runtime.get("backend") or "")
            runtime_model = _runtime_batch_model(batch_stt_runtime)
            if runtime_backend != batch_backend or (runtime_model and not _model_equivalent(runtime_model, batch_model)):
                restart_required = True
    return {
        "live": {
            "model_id": catalog["active"]["live"],
            "backend": live_backend,
            "provider": str(cfg.speech.provider or "") if live_backend == "provider" else None,
            "model": live_model,
        },
        "batch": {
            "model_id": catalog["active"]["batch"],
            "backend": batch_backend,
            "provider": str(cfg.batch.stt.provider or "") if batch_backend == "provider" else None,
            "model": batch_model,
        },
        "restart_required": restart_required,
    }


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _rewrite_section(text: str, section: str, values: dict[str, Any]) -> str:
    header = f"[{section}]"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == header), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(header)
        for key, value in values.items():
            lines.append(f"{key} = {_toml_value(value)}")
        return "\n".join(lines).rstrip() + "\n"
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if re.match(r"^\s*\[[^\]]+\]\s*$", lines[i]):
            end = i
            break
    found: set[str] = set()
    for i in range(start + 1, end):
        stripped = lines[i].lstrip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in values:
            indent = lines[i][: len(lines[i]) - len(stripped)]
            lines[i] = f"{indent}{key} = {_toml_value(values[key])}"
            found.add(key)
    insertion = end
    for key, value in values.items():
        if key not in found:
            lines.insert(insertion, f"{key} = {_toml_value(value)}")
            insertion += 1
    return "\n".join(lines).rstrip() + "\n"


def _persist_sections(path: Path, sections: list[tuple[str, dict[str, Any]]]) -> None:
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    for section, values in sections:
        text = _rewrite_section(text, section, values)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def _find_target(cfg: AppConfig, model_id: str) -> dict[str, Any]:
    wanted = str(model_id or "").strip()
    if not wanted:
        raise ValueError("missing_stt_model_id")
    catalog = stt_model_catalog(cfg)
    target = next((x for x in catalog["items"] if str(x.get("id")) == wanted), None)
    if target is None:
        raise ValueError(f"unknown_stt_model:{wanted}")
    if not bool(target.get("selectable")):
        raise ValueError(f"stt_model_not_available:{wanted}")
    return target


def set_stt_profile(cfg: AppConfig, *, scope: str, model_id: str, persist: bool = True) -> dict[str, Any]:
    scope = str(scope or "").strip().lower()
    if scope not in _VALID_SCOPES:
        raise ValueError(f"invalid_stt_scope:{scope}")
    target = _find_target(cfg, model_id)
    backend = str(target.get("backend") or "").strip().lower()
    if backend not in _VALID_BACKENDS:
        raise ValueError(f"unsupported_stt_backend:{backend}")
    model = str(target.get("model") or "").strip()
    provider = str(target.get("provider") or cfg.speech.provider or "main")
    response_format = str(target.get("response_format") or (cfg.speech.response_format if scope == "live" else cfg.batch.stt.response_format))
    language = str(target.get("language") or (cfg.speech.language if scope == "live" else cfg.batch.stt.language))

    sections: list[tuple[str, dict[str, Any]]] = []
    if scope == "live":
        values: dict[str, Any] = {"backend": backend, "model": model, "language": language, "response_format": response_format}
        if backend == "provider":
            values.update({"provider": provider, "provider_model": model})
        sections.append(("speech", values))
    else:
        values = {"backend": backend, "model": model, "language": language, "response_format": response_format}
        if backend == "provider":
            values.update({"provider": provider, "provider_model": model})
        sections.append(("batch.stt", values))
        if backend == "local_whisper":
            sections.append(("batch.stt.local_whisper", {"model": model}))
        elif backend == "local_moss" and model.lower().endswith(".gguf"):
            sections.append(("batch.stt.local_moss", {"model_path": model}))
        elif backend == "local_vosk":
            sections.append(("batch.stt.local_vosk", {"model_path": model}))

    config_path = cfg.loaded_config_path or default_config_path()
    if persist:
        _persist_sections(config_path, sections)
        cfg.loaded_config_path = config_path
        cfg.loaded_config_at = now_iso()
        try:
            cfg.loaded_config_mtime_ns = config_path.stat().st_mtime_ns
        except OSError:
            cfg.loaded_config_mtime_ns = None

    # Mettre à jour la vue de ce processus sans prétendre recharger les services siblings.
    if scope == "live":
        cfg.speech.backend = backend
        cfg.speech.model = model
        cfg.speech.language = language
        cfg.speech.response_format = response_format
        if backend == "provider":
            cfg.speech.provider = provider
            cfg.speech.provider_model = model
        elif backend == "local_whisper":
            cfg.speech.local_whisper.model = model
        elif backend == "local_moss" and model.lower().endswith(".gguf"):
            cfg.speech.local_moss.model_path = model
        elif backend == "local_vosk":
            cfg.speech.local_vosk.model_path = model
    else:
        cfg.batch.stt.backend = backend
        cfg.batch.stt.model = model
        cfg.batch.stt.language = language
        cfg.batch.stt.response_format = response_format
        if backend == "provider":
            cfg.batch.stt.provider = provider
            cfg.batch.stt.provider_model = model
        elif backend == "local_whisper":
            cfg.batch.stt.local_whisper.model = model
        elif backend == "local_moss" and model.lower().endswith(".gguf"):
            cfg.batch.stt.local_moss.model_path = model
        elif backend == "local_vosk":
            cfg.batch.stt.local_vosk.model_path = model

    return {
        "scope": scope,
        "model_id": str(target["id"]),
        "display_name": str(target.get("display_name") or target["id"]),
        "backend": backend,
        "provider": provider if backend == "provider" else None,
        "model": model,
        "persisted": bool(persist),
        "config_path": str(config_path),
        "restart_required": True,
        "restart_components": ["ambient-transcriber.service", "ambient-transcriber-api.service"],
    }
