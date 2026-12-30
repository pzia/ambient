from __future__ import annotations

import copy
import gc
import re
import tempfile
import time
import uuid
import wave
from pathlib import Path
from typing import Any

from .config import AppConfig
from .media import clip_wav_ms
from .providers import ProviderError
from .storage import (
    create_stt_comparison_job,
    get_session_audio_archive,
    get_stt_comparison_job,
    update_stt_comparison_job,
)
from .stt_backends import create_stt_backend

_WORD_RE = re.compile(r"\w+(?:['’]\w+)?", re.UNICODE)


def _word_tokens(text: str) -> list[str]:
    return [x.casefold() for x in _WORD_RE.findall(text or "")]


def _char_tokens(text: str) -> list[str]:
    return list(re.sub(r"\s+", "", (text or "").casefold()))


def _edit_distance(a: list[Any], b: list[Any]) -> int:
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def _error_rate(reference: list[Any], hypothesis: list[Any]) -> float | None:
    if not reference:
        return 0.0 if not hypothesis else None
    return _edit_distance(reference, hypothesis) / len(reference)


def _agreement(left: str, right: str) -> float | None:
    a = _word_tokens(left); b = _word_tokens(right)
    denom = max(len(a), len(b))
    if denom == 0:
        return 1.0
    return max(0.0, 1.0 - (_edit_distance(a, b) / denom))


def _wav_duration_seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / max(1, w.getframerate())
    except Exception:
        return None



def configured_stt_targets(cfg: AppConfig) -> list[dict[str, Any]]:
    """Retourne tous les modèles STT configurés, pas seulement le backend actif.

    Le registre [speech.models.*] permet plusieurs variantes d'un même backend.
    Les backends historiques et Vosk restent automatiquement découverts afin de
    préserver les configurations existantes.
    """
    targets: list[dict[str, Any]] = []
    key_index: dict[tuple[str, str, str], int] = {}

    def add(target_id: str, backend: str, *, provider: str = "", model: str = "", language: str = "", response_format: str = "", source: str) -> None:
        backend = backend.strip().lower()
        normalized_provider = provider.strip() if backend == "provider" else ""
        key = (backend, normalized_provider, model.strip())
        if backend not in {"provider", "local_whisper", "local_moss", "local_vosk"}:
            return
        item = {
            "id": target_id,
            "backend": backend,
            "provider": normalized_provider or None,
            "model": model.strip() or None,
            "language": language.strip() or cfg.speech.language,
            "response_format": response_format.strip() or ("json" if backend != "provider" else cfg.speech.response_format),
            "source": source,
            "active": False,
        }
        if key in key_index:
            if source == "speech.models":
                targets[key_index[key]] = item
            return
        key_index[key] = len(targets)
        targets.append(item)

    provider_model = str(cfg.speech.provider_model or (cfg.speech.model if cfg.speech.backend == "provider" else "")).strip()
    if provider_model:
        add(f"provider:{cfg.speech.provider}:{provider_model}", "provider", provider=cfg.speech.provider, model=provider_model, source="configured_backend")

    whisper_model = str(cfg.speech.local_whisper.model or (cfg.speech.model if cfg.speech.backend == "local_whisper" else "")).strip()
    if whisper_model:
        add(f"local_whisper:{Path(whisper_model).name or whisper_model}", "local_whisper", model=whisper_model, source="configured_backend")

    moss_model = str(cfg.speech.local_moss.model_path or (cfg.speech.local_moss.model if cfg.speech.backend == "local_moss" else "") or "").strip()
    if moss_model:
        add(f"local_moss:{Path(moss_model).name or moss_model}", "local_moss", model=moss_model, source="configured_backend")

    vosk_model = str(cfg.speech.local_vosk.model_path or (cfg.speech.model if cfg.speech.backend == "local_vosk" else "") or "").strip()
    if vosk_model:
        add(f"local_vosk:{Path(vosk_model).name or vosk_model}", "local_vosk", model=vosk_model, source="configured_backend")

    configured = cfg.speech.models if isinstance(cfg.speech.models, dict) else {}
    for name, raw in configured.items():
        if not isinstance(raw, dict):
            continue
        backend = str(raw.get("backend") or "").strip().lower()
        if not backend:
            continue
        model = str(raw.get("model") or "").strip()
        if backend == "local_whisper" and not model:
            model = str(cfg.speech.local_whisper.model or "")
        elif backend == "local_moss" and not model:
            model = str(cfg.speech.local_moss.model_path or cfg.speech.local_moss.model or "")
        elif backend == "local_vosk" and not model:
            model = str(cfg.speech.local_vosk.model_path or "")
        elif backend == "provider" and not model:
            model = provider_model
        add(
            str(name), backend,
            provider=str(raw.get("provider") or cfg.speech.provider), model=model,
            language=str(raw.get("language") or cfg.speech.language),
            response_format=str(raw.get("response_format") or ("json" if backend != "provider" else cfg.speech.response_format)),
            source="speech.models",
        )
    for item in targets:
        item["active"] = _matches_active_backend(cfg, item)
    return targets


def _target_cfg(cfg: AppConfig, target: dict[str, Any]) -> AppConfig:
    cloned = copy.deepcopy(cfg)
    backend = str(target["backend"])
    model = str(target.get("model") or "")
    cloned.speech.backend = backend
    cloned.speech.language = str(target.get("language") or cfg.speech.language)
    cloned.speech.response_format = str(target.get("response_format") or "json")
    cloned.speech.model = ""
    if backend == "provider":
        cloned.speech.provider = str(target.get("provider") or cfg.speech.provider)
        cloned.speech.provider_model = model
        cloned.speech.model = model
    elif backend == "local_whisper":
        cloned.speech.local_whisper.model = model or cloned.speech.local_whisper.model
    elif backend == "local_moss":
        if str(cloned.speech.local_moss.runtime or "auto").lower() in {"moss-transcribe.cpp", "cpp", "ggml", "auto"} and model.lower().endswith(".gguf"):
            cloned.speech.local_moss.model_path = model
        elif model:
            cloned.speech.local_moss.model = model
    elif backend == "local_vosk":
        cloned.speech.local_vosk.model_path = model or cloned.speech.local_vosk.model_path
        cloned.speech.model = model
    return cloned


def _matches_active_backend(cfg: AppConfig, target: dict[str, Any]) -> bool:
    backend = str(target.get("backend") or "")
    if backend != str(cfg.speech.backend or "provider"):
        return False
    model = str(target.get("model") or "").strip()
    if backend == "provider":
        active_model = str(cfg.speech.provider_model or cfg.speech.model or "").strip()
        return str(target.get("provider") or cfg.speech.provider) == cfg.speech.provider and model == active_model
    if backend == "local_whisper":
        active_model = str(cfg.speech.model or cfg.speech.local_whisper.model or "").strip()
        return model == active_model
    if backend == "local_moss":
        active_model = str(cfg.speech.local_moss.model_path or cfg.speech.local_moss.model or "").strip()
        return model == active_model
    if backend == "local_vosk":
        active_model = str(cfg.speech.model or cfg.speech.local_vosk.model_path or "").strip()
        return model == active_model
    return False


def compare_stt_models(cfg: AppConfig, audio_path: Path, *, target_ids: list[str] | None = None,
                       reference_text: str | None = None, progress_cb: Any | None = None,
                       active_backend: Any | None = None, repetitions: int = 1,
                       warmup: bool = False) -> dict[str, Any]:
    audio_path = audio_path.expanduser().resolve()
    if not audio_path.is_file():
        raise FileNotFoundError(audio_path)
    targets = configured_stt_targets(cfg)
    if target_ids:
        wanted = {str(x) for x in target_ids}
        targets = [x for x in targets if str(x["id"]) in wanted]
        missing = sorted(wanted - {str(x["id"]) for x in targets})
        if missing:
            raise ValueError("unknown_stt_comparison_targets:" + ",".join(missing))
    if not targets:
        raise ValueError("no_configured_stt_models")
    repetitions = max(1, min(5, int(repetitions or 1)))

    duration = _wav_duration_seconds(audio_path)
    results: list[dict[str, Any]] = []
    for idx, target in enumerate(targets):
        if progress_cb:
            progress_cb(idx / max(1, len(targets)), target)
        total_started = time.monotonic()
        row = {**target, "state": "failed", "text": "", "segments": [], "latency_ms": None, "rtf": None, "error": None}
        backend = None
        try:
            tcfg = _target_cfg(cfg, target)
            backend = active_backend if active_backend is not None and _matches_active_backend(cfg, target) else create_stt_backend(tcfg)
            load_started = time.monotonic()
            if not backend.ready():
                raise ProviderError(f"Backend indisponible: {backend.snapshot()}", kind="configuration")
            load_ms = max(0, round((time.monotonic() - load_started) * 1000))
            call_kwargs = {
                "model": str(target.get("model") or ""),
                "language": str(target.get("language") or cfg.speech.language),
                "response_format": str(target.get("response_format") or "json"),
            }
            if warmup:
                backend.transcribe(audio_path, **call_kwargs)
            latency_runs: list[int] = []
            payload: Any = None
            for _run in range(repetitions):
                run_started = time.monotonic()
                payload = backend.transcribe(audio_path, **call_kwargs)
                latency_runs.append(max(0, round((time.monotonic() - run_started) * 1000)))
            if not isinstance(payload, dict):
                payload = {"text": str(payload), "segments": []}
            sorted_runs = sorted(latency_runs)
            median_ms = sorted_runs[len(sorted_runs)//2] if len(sorted_runs) % 2 else round((sorted_runs[len(sorted_runs)//2-1] + sorted_runs[len(sorted_runs)//2]) / 2)
            text = str(payload.get("text") or "").strip()
            segments = [x for x in (payload.get("segments") or []) if isinstance(x, dict)]
            row.update({
                "state": "completed", "text": text, "segments": segments,
                "load_ms": load_ms, "warmup": bool(warmup), "repetitions": repetitions,
                "latency_runs_ms": latency_runs, "latency_ms": median_ms, "latency_median_ms": median_ms,
                "total_elapsed_ms": max(0, round((time.monotonic() - total_started) * 1000)),
                "rtf": (median_ms / 1000.0 / duration) if duration and duration > 0 else None,
                "word_count": len(_word_tokens(text)),
                "char_count": len(text),
                "speaker_labels": sorted({str(x.get("speaker")) for x in segments if x.get("speaker") not in {None, ""}}),
                "engine": backend.engine_name(),
            })
            if reference_text is not None:
                row["wer"] = _error_rate(_word_tokens(reference_text), _word_tokens(text))
                row["cer"] = _error_rate(_char_tokens(reference_text), _char_tokens(text))
        except Exception as exc:
            row["latency_ms"] = max(0, round((time.monotonic() - total_started) * 1000))
            row["error"] = str(exc)[:4000]
        finally:
            del backend
            gc.collect()
        results.append(row)

    pairwise: list[dict[str, Any]] = []
    completed = [x for x in results if x["state"] == "completed"]
    for i, left in enumerate(completed):
        for right in completed[i + 1:]:
            pairwise.append({
                "left_id": left["id"], "right_id": right["id"],
                "word_agreement": _agreement(str(left["text"]), str(right["text"])),
                "word_edit_distance": _edit_distance(_word_tokens(str(left["text"])), _word_tokens(str(right["text"]))),
            })
    if progress_cb:
        progress_cb(1.0, None)
    speed_order = [x["id"] for x in sorted(completed, key=lambda x: float(x.get("rtf") if x.get("rtf") is not None else 1e9))]
    quality_order = [x["id"] for x in sorted(completed, key=lambda x: (float(x.get("wer") if x.get("wer") is not None else 1e9), float(x.get("rtf") if x.get("rtf") is not None else 1e9)))] if reference_text is not None else []
    return {
        "audio": {"path": str(audio_path), "duration_seconds": duration},
        "benchmark": {"repetitions": repetitions, "warmup": bool(warmup), "latency_stat": "median"},
        "reference_provided": reference_text is not None,
        "ranking": {"speed": speed_order, "quality_then_speed": quality_order},
        "targets": [x["id"] for x in targets],
        "results": results,
        "pairwise": pairwise,
        "completed_count": len(completed),
        "failed_count": len(results) - len(completed),
    }


def request_session_stt_comparison(cfg: AppConfig, session_id: int, body: dict[str, Any]) -> dict[str, Any]:
    try:
        archive_id = int(body.get("audio_archive_id"))
    except (TypeError, ValueError):
        raise ValueError("invalid_audio_archive_id")
    archive = get_session_audio_archive(cfg.storage.database_path, archive_id)
    if not archive or int(archive.get("session_id") or 0) != session_id:
        raise KeyError("session_audio")
    audio_path = Path(str(archive.get("audio_path") or ""))
    if not audio_path.is_file():
        raise ValueError("session_audio_not_available")
    start = body.get("range_start_ms"); end = body.get("range_end_ms")
    try:
        start = max(0, int(start)) if start is not None else None
        end = max(0, int(end)) if end is not None else None
    except (TypeError, ValueError):
        raise ValueError("invalid_comparison_range")
    duration_ms = int(archive.get("duration_ms") or 0)
    if start is not None and end is not None and end <= start:
        raise ValueError("invalid_comparison_range")
    if start is not None and duration_ms and start >= duration_ms:
        raise ValueError("comparison_range_empty")
    max_ms = max(1, int(cfg.speech.comparison.max_audio_seconds or 180)) * 1000
    effective_start = int(start or 0)
    effective_end = int(end if end is not None else duration_ms)
    if duration_ms and effective_end > duration_ms:
        effective_end = duration_ms
    if effective_end <= effective_start:
        raise ValueError("comparison_range_empty")
    if effective_end - effective_start > max_ms:
        if start is None and end is None:
            raise ValueError("comparison_range_required")
        raise ValueError("comparison_range_too_large")
    request = {
        "audio_archive_id": archive_id,
        "range_start_ms": start,
        "range_end_ms": end,
        "target_ids": [str(x) for x in (body.get("target_ids") or [])] if isinstance(body.get("target_ids"), list) else None,
        "reference_text": str(body.get("reference_text")) if body.get("reference_text") is not None else None,
        "repetitions": max(1, min(5, int(body.get("repetitions") or 1))),
        "warmup": bool(body.get("warmup", False)),
    }
    return create_stt_comparison_job(cfg.storage.database_path, job_id=uuid.uuid4().hex, session_id=session_id, request=request)


def execute_stt_comparison_job(cfg: AppConfig, job_id: str, *, active_backend: Any | None = None) -> dict[str, Any]:
    job = get_stt_comparison_job(cfg.storage.database_path, job_id)
    if not job:
        raise KeyError("stt_comparison_job")
    req = job.get("request") or {}
    archive = get_session_audio_archive(cfg.storage.database_path, int(req["audio_archive_id"]))
    if not archive:
        raise KeyError("session_audio")
    src = Path(str(archive.get("audio_path") or ""))
    if not src.is_file():
        raise FileNotFoundError(src)
    update_stt_comparison_job(cfg.storage.database_path, job_id, state="running", progress=0.01)
    temp: tempfile.TemporaryDirectory[str] | None = None
    audio = src
    try:
        start = req.get("range_start_ms"); end = req.get("range_end_ms")
        if start is not None or end is not None:
            temp = tempfile.TemporaryDirectory(prefix="ambient-stt-compare-")
            duration_ms = int(archive.get("duration_ms") or 0)
            effective_start = int(start or 0); effective_end = int(end if end is not None else duration_ms)
            audio = Path(temp.name) / "clip.wav"
            clip_wav_ms(src, audio, effective_start, effective_end)

        def progress(frac: float, _target: Any) -> None:
            update_stt_comparison_job(cfg.storage.database_path, job_id, progress=0.05 + 0.9 * frac)

        result = compare_stt_models(
            cfg, audio,
            target_ids=req.get("target_ids"),
            reference_text=req.get("reference_text"),
            progress_cb=progress,
            active_backend=active_backend,
            repetitions=int(req.get("repetitions") or 1),
            warmup=bool(req.get("warmup", False)),
        )
        # Ne pas exposer le chemin temporaire dans le résultat durable.
        result["audio"].update({"audio_archive_id": int(req["audio_archive_id"]), "range_start_ms": start, "range_end_ms": end})
        result["audio"].pop("path", None)
        update_stt_comparison_job(cfg.storage.database_path, job_id, state="completed", progress=1.0, result=result, completed=True)
        return result
    except Exception as exc:
        update_stt_comparison_job(cfg.storage.database_path, job_id, state="failed", last_error=str(exc), completed=True)
        raise
    finally:
        if temp is not None:
            temp.cleanup()
