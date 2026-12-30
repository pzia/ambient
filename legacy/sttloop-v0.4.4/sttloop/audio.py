from __future__ import annotations

import hashlib
import subprocess
import wave
from pathlib import Path


def sha256_file(path: Path, block: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(block):
            h.update(chunk)
    return h.hexdigest()


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nk=1:nw=1", str(path)],
            capture_output=True,
            text=True,
            check=True,
        )
        return float(proc.stdout.strip())


def ensure_clip(src: Path, start: float, duration: float, out: Path) -> Path:
    if out.exists() and out.stat().st_size > 44:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.wav")
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{duration:.3f}",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-y", str(tmp),
        ],
        check=True,
    )
    tmp.replace(out)
    return out
