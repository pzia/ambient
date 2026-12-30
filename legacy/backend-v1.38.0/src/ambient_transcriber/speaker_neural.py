from __future__ import annotations

import json
import os
import tempfile
import wave
from pathlib import Path
from typing import Any

from .speaker_vectors import Voiceprint, normalize_vector

MODEL_REPOS = {
    "wespeaker-resnet34": "Wespeaker/wespeaker-voxceleb-resnet34-LM",
    "wespeaker-ecapa512": "Wespeaker/wespeaker-ecapa-tdnn512-LM",
    "wespeaker-resnet293": "Wespeaker/wespeaker-voxceleb-resnet293-LM",
    "campplus": "csukuangfj/speaker-embedding-models",
    "campplus-zh-en": "csukuangfj/speaker-embedding-models",
    "eres2net": "csukuangfj/speaker-embedding-models",
    "titanet-small": "csukuangfj/speaker-embedding-models",
    "titanet-large": "csukuangfj/speaker-embedding-models",
    "redimnet-b2": "OpenVoiceOS/redimnet-b2-vox2-onnx",
}

_EMBEDDERS: dict[str, Any] = {}


def neural_model_id(alias: str) -> str:
    return f"speakeronnx:{alias}"


def _hf_cache_root() -> Path:
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]).expanduser() / "hub"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "huggingface" / "hub"


def model_cache_present(alias: str) -> bool:
    repo = MODEL_REPOS.get(alias)
    if not repo:
        return False
    marker = "models--" + repo.replace("/", "--")
    root = _hf_cache_root()
    path = root / marker
    return path.exists() and any(path.rglob("*.onnx"))


def neural_status(alias: str, *, allow_download: bool = False) -> dict[str, Any]:
    try:
        import speakeronnx  # noqa: F401
        installed = True
    except Exception:
        installed = False
    cached = model_cache_present(alias)
    return {
        "backend": "speakeronnx",
        "model": alias,
        "model_id": neural_model_id(alias),
        "package_installed": installed,
        "model_cached": cached,
        "allow_download": bool(allow_download),
        "ready": bool(installed and (cached or allow_download)),
        "install_hint": "ambient-transcriber speaker-neural-install",
        "download_is_explicit": not bool(allow_download),
    }


def _slice_wav(path: Path, start_s: float | None, end_s: float | None) -> tuple[Path, float]:
    with wave.open(str(path), "rb") as src:
        rate = src.getframerate(); channels = src.getnchannels(); width = src.getsampwidth()
        start = max(0, int((start_s or 0.0) * rate))
        stop = src.getnframes() if end_s is None else min(src.getnframes(), max(start, int(end_s * rate)))
        src.setpos(start)
        raw = src.readframes(max(0, stop - start))
    duration = (stop - start) / max(1, rate)
    fd, name = tempfile.mkstemp(prefix="ambient-speaker-", suffix=".wav")
    os.close(fd)
    out = Path(name)
    with wave.open(str(out), "wb") as dst:
        dst.setnchannels(channels); dst.setsampwidth(width); dst.setframerate(rate); dst.writeframes(raw)
    return out, duration


def extract_neural_voiceprint(
    path: Path,
    *,
    start_s: float | None = None,
    end_s: float | None = None,
    model: str = "wespeaker-resnet34",
    allow_download: bool = False,
) -> Voiceprint | None:
    status = neural_status(model, allow_download=allow_download)
    if not status["ready"]:
        return None
    from speakeronnx import SpeakerEmbedder
    embedder = _EMBEDDERS.get(model)
    if embedder is None:
        embedder = SpeakerEmbedder(model=model)
        _EMBEDDERS[model] = embedder
    tmp, duration = _slice_wav(path, start_s, end_s)
    try:
        if duration < 1.0:
            return None
        vector = embedder.embed(str(tmp))
        if hasattr(vector, "tolist"):
            vector = vector.tolist()
        while isinstance(vector, list) and len(vector) == 1 and isinstance(vector[0], list):
            vector = vector[0]
        values = [float(x) for x in vector]
        if not values:
            return None
        quality = min(1.0, duration / 8.0)
        return Voiceprint(vector=normalize_vector(values), quality=quality, duration_seconds=duration, model=neural_model_id(model))
    finally:
        tmp.unlink(missing_ok=True)


def dump_status(alias: str, *, allow_download: bool = False) -> str:
    return json.dumps(neural_status(alias, allow_download=allow_download), ensure_ascii=False, indent=2)
