from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import threading
import time
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlparse
from typing import Any, Protocol

from .config import AppConfig
from .providers import ProviderError, ProviderManager, _multipart, _request_json


class STTBackend(Protocol):
    backend_id: str

    def ready(self) -> bool: ...
    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> Any: ...
    def snapshot(self) -> dict[str, Any]: ...
    def engine_name(self) -> str: ...


def _capabilities(*, diarization: bool, word_timestamps: bool, streaming: bool = False) -> dict[str, bool]:
    return {
        "timestamps": True,
        "word_timestamps": bool(word_timestamps),
        "diarization": bool(diarization),
        "language_detection": True,
        "streaming": bool(streaming),
        "hotwords": False,
    }


class ProviderSTTBackend:
    backend_id = "provider"

    @property
    def effective_model(self) -> str:
        return (self.cfg.speech.provider_model or self.cfg.speech.model or "").strip()

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.manager = ProviderManager(cfg, cfg.speech.provider)

    def ready(self) -> bool:
        pcfg = self.cfg.provider(self.cfg.speech.provider)
        if not pcfg.base_url.strip() or not pcfg.api_key:
            return False
        return self.manager.ready()

    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> Any:
        effective = str(model or self.effective_model).strip()
        if not effective:
            raise ProviderError("Modèle STT provider absent", kind="configuration")
        return self.manager.transcribe(audio_path, model=effective, language=language, response_format=response_format)

    def snapshot(self) -> dict[str, Any]:
        snap = self.manager.snapshot()
        configured = bool(self.cfg.provider(self.cfg.speech.provider).base_url.strip() and self.cfg.provider(self.cfg.speech.provider).api_key)
        snap.update({
            "id": self.backend_id,
            "kind": "remote_provider",
            "selected": True,
            "configured": configured,
            "available": None,
            "ready": configured and snap.get("state") == "closed",
            "model": self.effective_model or None,
            "capabilities": _capabilities(
                diarization=self.cfg.speech.response_format == "diarized_json",
                word_timestamps=self.cfg.speech.response_format in {"verbose_json", "diarized_json"},
            ),
        })
        return snap

    def engine_name(self) -> str:
        return self.effective_model or f"provider:{self.cfg.speech.provider}"


class FasterWhisperSTTBackend:
    backend_id = "local_whisper"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.local = cfg.speech.local_whisper
        self._model: Any | None = None
        self._load_lock = threading.Lock()
        self._inference_slots = threading.BoundedSemaphore(max(1, int(self.local.num_workers or 1)))
        self._last_error: str | None = None
        self._last_success_at: str | None = None

    @property
    def effective_model(self) -> str:
        return (self.cfg.speech.model or self.local.model or "large-v3-turbo").strip()

    def _package_available(self) -> bool:
        return importlib.util.find_spec("faster_whisper") is not None

    def ready(self) -> bool:
        if not self._package_available():
            self._last_error = "Dépendance faster-whisper absente; exécuter ambient-transcriber stt-whisper-install"
            return False
        if not self.effective_model:
            self._last_error = "Modèle Whisper local absent"
            return False
        try:
            self._load()
        except ProviderError:
            return False
        return True

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            try:
                from faster_whisper import WhisperModel  # type: ignore
            except ImportError as exc:
                raise ProviderError(
                    "faster-whisper n'est pas installé; utiliser pip install 'ambient-transcriber[stt-whisper]'",
                    kind="configuration",
                ) from exc
            kwargs: dict[str, Any] = {
                "device": str(self.local.device or "auto"),
                "compute_type": str(self.local.compute_type or "default"),
                "local_files_only": not bool(self.local.allow_download),
            }
            if int(self.local.cpu_threads or 0) > 0:
                kwargs["cpu_threads"] = int(self.local.cpu_threads)
            if int(self.local.num_workers or 0) > 0:
                kwargs["num_workers"] = int(self.local.num_workers)
            if str(self.local.download_root or "").strip():
                kwargs["download_root"] = str(Path(str(self.local.download_root)).expanduser())
            try:
                self._model = WhisperModel(self.effective_model, **kwargs)
            except Exception as exc:
                self._last_error = str(exc)
                raise ProviderError(f"Chargement Whisper local impossible: {exc}", kind="configuration") from exc
            return self._model

    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> dict[str, Any]:
        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)
        loaded = self._load()
        kwargs: dict[str, Any] = {
            "beam_size": max(1, int(self.local.beam_size)),
            "word_timestamps": bool(self.local.word_timestamps),
            # Ambient possède déjà son propre VAD et son propre buffering ASR.
            "vad_filter": False,
        }
        if language and language.lower() not in {"auto", "none"}:
            kwargs["language"] = language
        try:
            with self._inference_slots:
                segments_iter, info = loaded.transcribe(str(audio_path), **kwargs)
                segments: list[dict[str, Any]] = []
                text_parts: list[str] = []
                for idx, seg in enumerate(segments_iter):
                    text = str(getattr(seg, "text", "") or "").strip()
                    if text:
                        text_parts.append(text)
                    row: dict[str, Any] = {
                        "id": int(getattr(seg, "id", idx) if getattr(seg, "id", None) is not None else idx),
                        "start": float(getattr(seg, "start", 0.0) or 0.0),
                        "end": float(getattr(seg, "end", 0.0) or 0.0),
                        "text": text,
                        "speaker": None,
                        # Signaux natifs Whisper conservés pour le garde anti-hallucination.
                        "avg_logprob": getattr(seg, "avg_logprob", None),
                        "no_speech_prob": getattr(seg, "no_speech_prob", None),
                        "compression_ratio": getattr(seg, "compression_ratio", None),
                    }
                    words = getattr(seg, "words", None)
                    if words:
                        row["words"] = [
                            {
                                "start": float(getattr(word, "start", 0.0) or 0.0),
                                "end": float(getattr(word, "end", 0.0) or 0.0),
                                "word": str(getattr(word, "word", "") or ""),
                                "probability": float(getattr(word, "probability", 0.0) or 0.0),
                            }
                            for word in words
                        ]
                    segments.append(row)
            self._last_error = None
            self._last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            return {
                "text": " ".join(text_parts).strip(),
                "language": str(getattr(info, "language", language) or language),
                "language_probability": getattr(info, "language_probability", None),
                "duration": getattr(info, "duration", None),
                "segments": segments,
            }
        except ProviderError:
            raise
        except Exception as exc:
            self._last_error = str(exc)
            raise ProviderError(f"Échec Whisper local: {exc}", kind="server") from exc

    def snapshot(self) -> dict[str, Any]:
        package = self._package_available()
        return {
            "id": self.backend_id,
            "kind": "local_inprocess",
            "runtime": "faster-whisper",
            "selected": self.cfg.speech.backend == self.backend_id,
            "configured": bool(self.effective_model),
            "available": package,
            "ready": (True if self._model is not None else (False if not package else None)),
            "model": self.effective_model,
            "device": str(self.local.device or "auto"),
            "compute_type": str(self.local.compute_type or "default"),
            "allow_download": bool(self.local.allow_download),
            "model_loaded": self._model is not None,
            "last_error": self._last_error,
            "last_success_at": self._last_success_at,
            "capabilities": _capabilities(diarization=False, word_timestamps=bool(self.local.word_timestamps)),
        }

    def engine_name(self) -> str:
        return f"local_whisper:faster-whisper:{self.effective_model}"


_SPEAKER_PREFIX = re.compile(r"^\s*\[(?P<speaker>[A-Za-z][A-Za-z0-9_-]{0,31})\]\s*(?P<text>.*)$", re.DOTALL)


def normalize_moss_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {"text": str(payload), "segments": []}
    result = dict(payload)
    normalized: list[dict[str, Any]] = []
    for idx, raw in enumerate(payload.get("segments") or []):
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        text = str(row.get("text") or "")
        speaker = row.get("speaker")
        match = _SPEAKER_PREFIX.match(text)
        if speaker in {None, ""} and match:
            speaker = match.group("speaker")
            text = match.group("text").strip()
        row["id"] = row.get("id", idx)
        row["text"] = text.strip()
        row["speaker"] = str(speaker) if speaker not in {None, ""} else None
        normalized.append(row)
    result["segments"] = normalized
    if normalized:
        result["text"] = " ".join(str(x.get("text") or "").strip() for x in normalized if str(x.get("text") or "").strip()).strip()
    return result


class MossSTTBackend:
    backend_id = "local_moss"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.local = cfg.speech.local_moss
        self._last_probe = 0.0
        self._probe_ok = False
        self._last_error: str | None = None
        self._last_success_at: str | None = None
        self._last_duration_ms: int | None = None
        self._inference_slots = threading.BoundedSemaphore(max(1, int(self.local.max_concurrency or 1)))

    @property
    def effective_model(self) -> str:
        return (self.cfg.speech.model or self.local.model or "OpenMOSS-Team/MOSS-Transcribe-Diarize").strip()

    def _runtime(self) -> str:
        return str(self.local.runtime or "auto").strip().lower()

    def _is_cpp(self) -> bool:
        runtime = self._runtime()
        if runtime == "auto":
            return bool(str(self.local.model_path or "").strip())
        return runtime in {"moss-transcribe.cpp", "moss-transcribe-cpp", "cpp", "ggml"}

    def _binary(self) -> str | None:
        configured = str(self.local.binary or "moss-transcribe").strip()
        if "/" in configured:
            path = Path(configured).expanduser()
            return str(path) if path.is_file() else None
        return shutil.which(configured)

    def _model_path(self) -> Path:
        return Path(str(self.local.model_path or "")).expanduser()

    def _base_url(self) -> str:
        value = str(self.local.base_url or "").strip().rstrip("/")
        if not value:
            return ""
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        loopback = host == "localhost"
        if host and not loopback:
            try:
                loopback = ip_address(host).is_loopback
            except ValueError:
                loopback = False
        if parsed.scheme not in {"http", "https"} or not loopback:
            raise ProviderError("local_moss exige une URL HTTP(S) loopback (localhost/127.0.0.0/8/::1)", kind="configuration")
        return value

    def _api_key(self) -> str | None:
        env = str(self.local.api_key_env or "").strip()
        return os.environ.get(env) if env else None

    def _cpp_ready(self) -> bool:
        binary = self._binary()
        model_path = self._model_path()
        if not binary:
            self._last_error = "Binaire moss-transcribe introuvable"
            self._probe_ok = False
            return False
        if not str(self.local.model_path or "").strip() or not model_path.is_file():
            self._last_error = "GGUF MOSS absent; renseigner speech.local_moss.model_path"
            self._probe_ok = False
            return False
        now = time.monotonic()
        if self._last_probe and now - self._last_probe < max(1.0, float(self.local.probe_cache_seconds)):
            return self._probe_ok
        self._last_probe = now
        try:
            # moss-transcribe.cpp est un CLI à sous-commandes et n'accepte pas
            # --help au niveau racine. Un lancement sans argument est volontaire :
            # il force le loader ELF à résoudre les dépendances, puis le CLI affiche
            # son usage sans charger le GGUF ni lancer d'inférence.
            probe = subprocess.run([binary], capture_output=True, text=True, timeout=3, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            self._last_error = f"Binaire MOSS non exécutable: {exc}"
            self._probe_ok = False
            return False
        output = "\n".join(part for part in (probe.stdout, probe.stderr) if part).strip()
        lowered = output.lower()
        loader_errors = (
            "error while loading shared libraries",
            "cannot open shared object file",
            "symbol lookup error",
        )
        if any(marker in lowered for marker in loader_errors):
            message = (output or f"exit {probe.returncode}")[-1200:]
            self._last_error = f"Probe moss-transcribe.cpp en échec: {message}"
            self._probe_ok = False
            return False
        # Le CLI renvoie normalement un code non nul sans sous-commande. Tant
        # qu'il a démarré et affiche son usage/les sous-commandes connues, le
        # probe est réussi. Cela évite tout chargement de modèle sur /status.
        looks_like_cli_usage = (
            "usage" in lowered
            or "transcribe" in lowered
            or "info" in lowered
            or probe.returncode == 0
        )
        if not looks_like_cli_usage:
            message = (output or f"exit {probe.returncode}")[-1200:]
            self._last_error = f"Probe moss-transcribe.cpp en échec: {message}"
            self._probe_ok = False
            return False
        self._last_error = None
        self._probe_ok = True
        return True

    def _server_probe(self) -> bool:
        try:
            base = self._base_url()
        except ProviderError as exc:
            self._last_error = str(exc)
            self._probe_ok = False
            return False
        if not base:
            self._last_error = "URL du serveur MOSS local absente"
            return False
        path = str(self.local.health_path or "/health")
        if not path.startswith("/"):
            path = "/" + path
        try:
            _request_json(base + path, api_key=self._api_key(), timeout=min(2, int(self.local.timeout_seconds)))
        except ProviderError as exc:
            self._last_error = str(exc)
            self._probe_ok = False
            return False
        self._last_error = None
        self._probe_ok = True
        return True

    def ready(self) -> bool:
        if self._is_cpp():
            return self._cpp_ready()
        now = time.monotonic()
        if now - self._last_probe < max(1.0, float(self.local.probe_cache_seconds)):
            return self._probe_ok
        self._last_probe = now
        return self._server_probe()

    @staticmethod
    def _normalize_cpp_json(payload: Any) -> dict[str, Any]:
        if isinstance(payload, list):
            payload = {"segments": payload}
        if not isinstance(payload, dict):
            return {"text": str(payload), "segments": []}
        result = dict(payload)
        raw_segments = payload.get("segments")
        if not isinstance(raw_segments, list):
            # Some CLI builds emit the JSON array as the top-level value; handled above.
            raw_segments = []
        segments: list[dict[str, Any]] = []
        for idx, raw in enumerate(raw_segments):
            if not isinstance(raw, dict):
                continue
            row = dict(raw)
            speaker = row.get("speaker")
            if isinstance(speaker, int):
                speaker = f"S{speaker + 1:02d}"
            elif isinstance(speaker, str):
                stripped = speaker.strip()
                if stripped.isdigit():
                    speaker = f"S{int(stripped) + 1:02d}"
                else:
                    speaker = stripped
            row["id"] = row.get("id", idx)
            row["speaker"] = speaker or None
            row["text"] = str(row.get("text") or "").strip()
            segments.append(row)
        result["segments"] = segments
        result["text"] = " ".join(str(x.get("text") or "").strip() for x in segments if str(x.get("text") or "").strip()).strip()
        return result

    def _transcribe_cpp(self, audio_path: Path) -> dict[str, Any]:
        binary = self._binary()
        model_path = self._model_path()
        if not binary or not model_path.is_file():
            self._cpp_ready()
            raise ProviderError(self._last_error or "Runtime MOSS C++ indisponible", kind="configuration")
        command = [binary, "transcribe", str(model_path), str(audio_path), "--format", "json"]
        if int(self.local.max_new_tokens or 0) > 0:
            command.extend(["--max-new", str(int(self.local.max_new_tokens))])
        env = os.environ.copy()
        if int(self.local.threads or 0) > 0:
            env["MTD_THREADS"] = str(int(self.local.threads))
        device = str(self.local.device or "auto").strip().lower()
        if device and device != "auto":
            env["MTD_DEVICE"] = device
        started = time.monotonic()
        try:
            with self._inference_slots:
                proc = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=max(1, int(self.local.timeout_seconds)),
                    check=False,
                    env=env,
                )
        except (OSError, subprocess.SubprocessError) as exc:
            self._last_error = str(exc)
            # Un timeout d'inférence ne signifie pas que le binaire est indisponible.
            if isinstance(exc, OSError):
                self._probe_ok = False
            raise ProviderError(f"Échec moss-transcribe.cpp: {exc}", kind="server") from exc
        self._last_duration_ms = max(0, round((time.monotonic() - started) * 1000))
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[-2000:]
            self._last_error = message
            self._probe_ok = False
            raise ProviderError(f"moss-transcribe.cpp a échoué: {message}", kind="server")
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            self._last_error = f"JSON MOSS C++ invalide: {exc}"
            raise ProviderError(self._last_error, kind="server") from exc
        self._last_error = None
        self._probe_ok = True
        self._last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return self._normalize_cpp_json(payload)

    def _transcribe_server(self, audio_path: Path, *, language: str) -> dict[str, Any]:
        base = self._base_url()
        if not base:
            raise ProviderError("URL du serveur MOSS local absente", kind="configuration")
        fields = {
            "model": self.effective_model,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if language and language.lower() not in {"auto", "none"}:
            fields["language"] = language
        if int(self.local.max_new_tokens or 0) > 0:
            fields["max_new_tokens"] = str(int(self.local.max_new_tokens))
        body, boundary = _multipart(fields, "file", audio_path)
        try:
            payload = _request_json(
                base + "/v1/audio/transcriptions",
                api_key=self._api_key(),
                method="POST",
                body=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                timeout=int(self.local.timeout_seconds),
            )
        except ProviderError as exc:
            self._last_error = str(exc)
            self._probe_ok = False
            raise
        self._last_error = None
        self._probe_ok = True
        self._last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return normalize_moss_payload(payload)

    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> dict[str, Any]:
        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)
        if self._is_cpp():
            return self._transcribe_cpp(audio_path)
        return self._transcribe_server(audio_path, language=language)

    def snapshot(self) -> dict[str, Any]:
        runtime = self._runtime()
        if self._is_cpp():
            binary = self._binary()
            model_path = self._model_path()
            configured = bool(binary and str(self.local.model_path or "").strip() and model_path.is_file())
            return {
                "id": self.backend_id,
                "kind": "local_binary",
                "runtime": "moss-transcribe.cpp",
                "selected": self.cfg.speech.backend == self.backend_id,
                "configured": configured,
                "available": bool(binary),
                "ready": (self._cpp_ready() if configured else False),
                "binary": binary,
                "model": model_path.name if model_path.is_file() else None,
                "model_path": str(model_path) if str(self.local.model_path or "").strip() else None,
                "device": str(self.local.device or "auto"),
                "threads": int(self.local.threads or 0),
                "response_format": "json",
                "max_new_tokens": int(self.local.max_new_tokens),
                "max_concurrency": max(1, int(self.local.max_concurrency or 1)),
                "last_error": self._last_error,
                "last_success_at": self._last_success_at,
                "last_duration_ms": self._last_duration_ms,
                "capabilities": _capabilities(diarization=True, word_timestamps=False),
            }
        try:
            base_url = self._base_url()
            configured = bool(base_url and self.effective_model)
        except ProviderError as exc:
            base_url = ""
            configured = False
            self._last_error = str(exc)
        return {
            "id": self.backend_id,
            "kind": "local_openai_compatible",
            "runtime": ("sglang-omni" if runtime == "auto" else runtime),
            "selected": self.cfg.speech.backend == self.backend_id,
            "configured": configured,
            "available": self._probe_ok if self._last_probe else None,
            "ready": self._probe_ok if self._last_probe else None,
            "base_url": base_url or None,
            "model": self.effective_model,
            "response_format": "verbose_json",
            "max_new_tokens": int(self.local.max_new_tokens),
            "last_error": self._last_error,
            "last_success_at": self._last_success_at,
            "capabilities": _capabilities(diarization=True, word_timestamps=False),
        }

    def engine_name(self) -> str:
        if self._is_cpp():
            name = self._model_path().name or "moss-gguf"
            return f"local_moss:moss-transcribe.cpp:{name}"
        return f"local_moss:{self.effective_model}"

def create_stt_backend(cfg: AppConfig) -> STTBackend:
    backend = str(cfg.speech.backend or "provider").strip().lower()
    if backend == "provider":
        return ProviderSTTBackend(cfg)
    if backend == "local_whisper":
        return FasterWhisperSTTBackend(cfg)
    if backend == "local_moss":
        return MossSTTBackend(cfg)
    if backend == "local_vosk":
        from .stt_vosk import VoskSTTBackend
        return VoskSTTBackend(cfg)
    raise ProviderError(f"Backend STT inconnu: {backend}", kind="configuration")


def stt_backend_catalog(cfg: AppConfig, *, probe_selected: bool = False) -> dict[str, Any]:
    selected = str(cfg.speech.backend or "provider").strip().lower()
    items: list[dict[str, Any]] = []
    for backend_id in ("provider", "local_whisper", "local_moss", "local_vosk"):
        if backend_id == "provider":
            p = cfg.provider(cfg.speech.provider)
            item = {
                "id": "provider",
                "kind": "remote_provider",
                "selected": selected == "provider",
                "configured": bool(p.base_url and p.api_key),
                "available": None,
                "ready": None,
                "model": (cfg.speech.provider_model or (cfg.speech.model if selected == "provider" else "")) or None,
                "provider": cfg.speech.provider,
                "capabilities": _capabilities(
                    diarization=cfg.speech.response_format == "diarized_json",
                    word_timestamps=cfg.speech.response_format in {"verbose_json", "diarized_json"},
                ),
            }
        elif backend_id == "local_whisper":
            item = FasterWhisperSTTBackend(cfg).snapshot()
        elif backend_id == "local_moss":
            moss = MossSTTBackend(cfg)
            if probe_selected and selected == "local_moss":
                moss.ready()
            item = moss.snapshot()
        else:
            from .stt_vosk import VoskSTTBackend
            vosk = VoskSTTBackend(cfg)
            if probe_selected and selected == "local_vosk":
                vosk.ready()
            item = vosk.snapshot()
        items.append(item)
    return {"selected": selected, "items": items}
