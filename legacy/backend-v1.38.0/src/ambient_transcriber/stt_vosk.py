from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import AppConfig
from .providers import ProviderError


def _capabilities(*, word_timestamps: bool) -> dict[str, bool]:
    return {
        "timestamps": True,
        "word_timestamps": bool(word_timestamps),
        "diarization": False,
        "streaming": False,
        "language_detection": False,
    }


def _is_vosk_wav(path: Path, sample_rate: int) -> bool:
    try:
        with wave.open(str(path), "rb") as reader:
            return (
                reader.getcomptype() == "NONE"
                and reader.getnchannels() == 1
                and reader.getsampwidth() == 2
                and reader.getframerate() == int(sample_rate)
            )
    except (wave.Error, OSError):
        return False


@contextmanager
def normalized_vosk_audio(path: Path, sample_rate: int = 16000) -> Iterator[Path]:
    """Yield a mono PCM16 WAV accepted by Vosk, transcoding only when needed."""
    path = path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if _is_vosk_wav(path, sample_rate):
        yield path
        return
    binary = shutil.which("ffmpeg")
    if not binary:
        raise ProviderError(
            "ffmpeg est requis pour normaliser une entrée non PCM mono 16 kHz pour Vosk",
            kind="configuration",
        )
    with tempfile.TemporaryDirectory(prefix="ambient-vosk-") as td:
        output = Path(td) / "input.wav"
        command = [
            binary, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            "-i", str(path), "-vn", "-ac", "1", "-ar", str(int(sample_rate)),
            "-c:a", "pcm_s16le", str(output),
        ]
        try:
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("Normalisation audio Vosk expirée", kind="timeout") from exc
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode("utf-8", errors="replace")[-1000:] if exc.stderr else str(exc)
            raise ProviderError(f"Normalisation audio Vosk impossible: {detail}", kind="server") from exc
        if not _is_vosk_wav(output, sample_rate):
            raise ProviderError("ffmpeg n'a pas produit un WAV Vosk compatible", kind="server")
        yield output


class VoskSTTBackend:
    backend_id = "local_vosk"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.local = cfg.speech.local_vosk
        self._model: Any | None = None
        self._load_lock = threading.Lock()
        self._last_error: str | None = None
        self._last_success_at: str | None = None

    @property
    def effective_model(self) -> str:
        # The generic speech.model belongs to the currently selected backend.
        # When Vosk is only present in the model/backend catalogue while Whisper
        # remains selected, it must use its own configured model_path.
        if str(self.cfg.speech.backend or "").strip().lower() == self.backend_id:
            return str(self.cfg.speech.model or self.local.model_path or "").strip()
        return str(self.local.model_path or "").strip()

    def _package_available(self) -> bool:
        return importlib.util.find_spec("vosk") is not None

    def _model_available(self) -> bool:
        return bool(self.effective_model and Path(self.effective_model).expanduser().is_dir())

    def _load(self) -> Any:
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            if not self._package_available():
                raise ProviderError(
                    "vosk n'est pas installé; utiliser pip install 'ambient-transcriber[stt-vosk]'",
                    kind="configuration",
                )
            model_path = Path(self.effective_model).expanduser()
            if not model_path.is_dir():
                raise ProviderError(f"Modèle Vosk absent: {model_path}", kind="configuration")
            try:
                from vosk import Model  # type: ignore

                self._model = Model(str(model_path))
            except ProviderError:
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                self._last_error = str(exc)
                raise ProviderError(f"Chargement Vosk impossible: {exc}", kind="configuration") from exc
            return self._model

    def ready(self) -> bool:
        if not self._package_available():
            self._last_error = "Dépendance vosk absente; installer ambient-transcriber[stt-vosk]"
            return False
        if not self._model_available():
            self._last_error = f"Modèle Vosk absent: {self.effective_model or '(non configuré)'}"
            return False
        try:
            self._load()
        except ProviderError:
            return False
        return True

    @staticmethod
    def _result_segment(payload: dict[str, Any], index: int, fallback_start: float) -> dict[str, Any] | None:
        if not payload.get("text") and not payload.get("result") and isinstance(payload.get("alternatives"), list) and payload["alternatives"]:
            first = payload["alternatives"][0]
            if isinstance(first, dict):
                payload = first
        text = str(payload.get("text") or "").strip()
        words_raw = payload.get("result") if isinstance(payload.get("result"), list) else []
        words: list[dict[str, Any]] = []
        for raw in words_raw:
            if not isinstance(raw, dict):
                continue
            word = str(raw.get("word") or "").strip()
            if not word:
                continue
            words.append({
                "start": float(raw.get("start") or 0.0),
                "end": float(raw.get("end") or 0.0),
                "word": word,
                "probability": float(raw.get("conf") or 0.0),
            })
        if not text and words:
            text = " ".join(str(x["word"]) for x in words).strip()
        if not text:
            return None
        start = float(words[0]["start"]) if words else float(fallback_start)
        end = float(words[-1]["end"]) if words else start
        row: dict[str, Any] = {
            "id": index,
            "start": start,
            "end": max(start, end),
            "text": text,
            "speaker": None,
        }
        if words:
            row["words"] = words
        return row

    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str) -> dict[str, Any]:
        loaded = self._load()
        try:
            from vosk import KaldiRecognizer  # type: ignore
        except ImportError as exc:
            raise ProviderError("Module vosk incomplet: KaldiRecognizer absent", kind="configuration") from exc

        sample_rate = max(8000, int(self.local.sample_rate or 16000))
        segments: list[dict[str, Any]] = []
        text_parts: list[str] = []
        last_end = 0.0
        try:
            with normalized_vosk_audio(audio_path, sample_rate) as normalized:
                recognizer = KaldiRecognizer(loaded, sample_rate)
                if bool(self.local.word_timestamps) and hasattr(recognizer, "SetWords"):
                    recognizer.SetWords(True)
                if int(self.local.max_alternatives or 0) > 0 and hasattr(recognizer, "SetMaxAlternatives"):
                    recognizer.SetMaxAlternatives(int(self.local.max_alternatives))
                with wave.open(str(normalized), "rb") as reader:
                    while True:
                        data = reader.readframes(4000)
                        if not data:
                            break
                        if recognizer.AcceptWaveform(data):
                            raw = json.loads(str(recognizer.Result() or "{}"))
                            row = self._result_segment(raw, len(segments), last_end)
                            if row is not None:
                                segments.append(row)
                                text_parts.append(str(row["text"]))
                                last_end = float(row["end"])
                    final = json.loads(str(recognizer.FinalResult() or "{}"))
                    row = self._result_segment(final, len(segments), last_end)
                    if row is not None:
                        segments.append(row)
                        text_parts.append(str(row["text"]))
                        last_end = float(row["end"])
            self._last_error = None
            self._last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            return {
                "text": " ".join(text_parts).strip(),
                "language": language or self.cfg.speech.language,
                "segments": segments,
                "duration": last_end if last_end > 0 else None,
            }
        except ProviderError:
            raise
        except (OSError, RuntimeError, ValueError, wave.Error, json.JSONDecodeError) as exc:
            self._last_error = str(exc)
            raise ProviderError(f"Échec Vosk local: {exc}", kind="server") from exc

    def snapshot(self) -> dict[str, Any]:
        package = self._package_available()
        model_available = self._model_available()
        return {
            "id": self.backend_id,
            "kind": "local_inprocess",
            "runtime": "vosk",
            "selected": self.cfg.speech.backend == self.backend_id,
            "configured": bool(self.effective_model),
            "available": bool(package and model_available),
            "ready": True if self._model is not None else (False if not package or not model_available else None),
            "model": self.effective_model or None,
            "language": self.cfg.speech.language,
            "sample_rate": int(self.local.sample_rate or 16000),
            "model_loaded": self._model is not None,
            "last_error": self._last_error,
            "last_success_at": self._last_success_at,
            "capabilities": _capabilities(word_timestamps=bool(self.local.word_timestamps)),
        }

    def engine_name(self) -> str:
        return f"local_vosk:vosk:{Path(self.effective_model).name or self.effective_model or 'model'}"
