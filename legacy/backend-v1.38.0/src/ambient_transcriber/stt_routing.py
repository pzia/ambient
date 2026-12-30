from __future__ import annotations

import copy
import threading
import time
from pathlib import Path
from typing import Any

from .config import AppConfig
from .storage import get_provider_block, speech_backlog_status
from .stt_backends import STTBackend, create_stt_backend


def _configured_overflow_model(cfg: AppConfig, provider_name: str) -> str:
    """Résout le modèle provider sans dépendre du backend STT actif."""
    explicit = str(cfg.speech.routing.overflow_model or "").strip()
    if explicit:
        return explicit
    provider_model = str(cfg.speech.provider_model or "").strip()
    if provider_model and str(cfg.speech.provider or "main") == provider_name:
        return provider_model
    configured = cfg.speech.models if isinstance(cfg.speech.models, dict) else {}
    for raw in configured.values():
        if not isinstance(raw, dict):
            continue
        if str(raw.get("backend") or "").strip().lower() != "provider":
            continue
        model_provider = str(raw.get("provider") or cfg.speech.provider or "main").strip()
        model = str(raw.get("model") or "").strip()
        if model_provider == provider_name and model:
            return model
    if str(cfg.speech.backend or "").strip().lower() == "provider":
        return str(cfg.speech.model or "").strip()
    return ""


class HybridSTTRouter:
    """Route les nouveaux jobs live vers le local ou le provider de débordement.

    Les jobs déjà démarrés ne migrent jamais. L'hystérésis est partagée entre les
    workers du daemon afin d'éviter un basculement à chaque chunk autour du seuil.
    """

    def __init__(self, cfg: AppConfig, local_backend: STTBackend) -> None:
        self.cfg = cfg
        self.local = local_backend
        self._lock = threading.Lock()
        self._overflow_active = False
        self._last_reason = "fixed"
        self.overflow: STTBackend | None = None
        self._overflow_config_error: str | None = None
        routing = cfg.speech.routing
        if str(routing.mode or "fixed").lower() == "hybrid" and str(cfg.speech.backend or "provider").lower() != "provider":
            provider_name = str(routing.overflow_provider or cfg.speech.provider or "main").strip()
            overflow_model = _configured_overflow_model(cfg, provider_name)
            if overflow_model:
                cloned = copy.deepcopy(cfg)
                cloned.speech.backend = "provider"
                cloned.speech.provider = provider_name
                cloned.speech.provider_model = overflow_model
                cloned.speech.model = overflow_model
                self.overflow = create_stt_backend(cloned)
            else:
                self._overflow_config_error = "overflow_model_missing"
        self._overflow_slots = threading.BoundedSemaphore(max(1, int(routing.max_overflow_concurrency or 1)))

    @property
    def mode(self) -> str:
        value = str(self.cfg.speech.routing.mode or "fixed").strip().lower()
        return value if value in {"fixed", "hybrid"} else "fixed"

    def ready(self) -> bool:
        if self.local.ready():
            return True
        return bool(self.overflow is not None and self._overflow_allowed() and self.overflow.ready())

    def _overflow_allowed(self) -> bool:
        if self.overflow is None:
            return False
        provider_name = str(self.cfg.speech.routing.overflow_provider or self.cfg.speech.provider)
        return get_provider_block(self.cfg.storage.database_path, provider_name) is None

    def _decision(self) -> tuple[STTBackend, dict[str, Any]]:
        backlog = speech_backlog_status(self.cfg.storage.database_path)
        if self.mode != "hybrid" or self.overflow is None:
            self._last_reason = "fixed"
            return self.local, {"route": "local", "reason": "fixed", "backlog": backlog}

        # Pression totale = pending + jobs déjà claim/running. Un second worker
        # ne doit pas masquer le backlog simplement parce qu'il a déjà claim son job.
        audio_s = float(backlog.get("work_audio_seconds", backlog.get("pending_audio_seconds")) or 0.0)
        age_s = float(backlog.get("oldest_pending_age_seconds") or 0.0)
        r = self.cfg.speech.routing
        with self._lock:
            if self._overflow_active:
                if audio_s <= max(0.0, float(r.recover_below_audio_seconds)):
                    self._overflow_active = False
                    self._last_reason = "backlog-recovered"
            elif audio_s >= max(0.0, float(r.offload_after_audio_seconds)) or age_s >= max(0.0, float(r.offload_after_oldest_seconds)):
                self._overflow_active = True
                self._last_reason = "backlog-threshold"
            use_overflow = self._overflow_active

        if use_overflow and self._overflow_allowed():
            if self.overflow.ready():
                return self.overflow, {"route": "overflow-provider", "reason": self._last_reason, "backlog": backlog}
            self._last_reason = "overflow-unavailable"
        return self.local, {"route": "local", "reason": self._last_reason, "backlog": backlog}

    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> tuple[Any, STTBackend, dict[str, Any], int]:
        backend, info = self._decision()
        started = time.monotonic()
        if backend is self.overflow:
            with self._overflow_slots:
                payload = backend.transcribe(audio_path, model="", language=language, response_format=response_format)
        else:
            payload = backend.transcribe(audio_path, model=model, language=language, response_format=response_format)
        elapsed_ms = max(0, round((time.monotonic() - started) * 1000))
        return payload, backend, info, elapsed_ms

    def snapshot(self) -> dict[str, Any]:
        backlog = speech_backlog_status(self.cfg.storage.database_path)
        routing = self.cfg.speech.routing
        with self._lock:
            active = self._overflow_active
            reason = self._last_reason
        return {
            "mode": self.mode,
            "active_route": "overflow-provider" if active and self.overflow is not None else "local",
            "reason": reason,
            "thresholds": {
                "offload_after_audio_seconds": float(routing.offload_after_audio_seconds),
                "offload_after_oldest_seconds": float(routing.offload_after_oldest_seconds),
                "recover_below_audio_seconds": float(routing.recover_below_audio_seconds),
            },
            "backlog": backlog,
            "local": self.local.snapshot(),
            "overflow": self.overflow.snapshot() if self.overflow is not None else None,
            "overflow_config_error": self._overflow_config_error,
        }
