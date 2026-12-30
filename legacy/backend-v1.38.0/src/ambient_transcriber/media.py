from __future__ import annotations

import wave
from pathlib import Path
from typing import Any


def clip_wav_ms(src: Path, dst: Path, start_ms: int, end_ms: int) -> dict[str, Any]:
    """Copy one PCM WAV time range without decoding/re-encoding samples."""
    with wave.open(str(src), "rb") as reader:
        rate = reader.getframerate()
        channels = reader.getnchannels()
        sample_width = reader.getsampwidth()
        if reader.getcomptype() != "NONE":
            raise RuntimeError(f"WAV compressé non supporté: {reader.getcomptype()}")
        start = min(max(0, round(int(start_ms) * rate / 1000)), reader.getnframes())
        end = min(max(start, round(int(end_ms) * rate / 1000)), reader.getnframes())
        reader.setpos(start)
        frames = reader.readframes(max(0, end - start))
        params = reader.getparams()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as writer:
        writer.setparams(params)
        writer.writeframes(frames)
    actual_frames = len(frames) // max(1, channels * sample_width)
    return {
        "path": str(dst),
        "sample_rate": rate,
        "channels": channels,
        "sample_width_bytes": sample_width,
        "duration_seconds": actual_frames / max(1, rate),
    }


def clip_wav_seconds(src: Path, dst: Path, start_seconds: float, duration_seconds: float) -> dict[str, Any]:
    start_ms = max(0, round(float(start_seconds) * 1000))
    end_ms = max(start_ms, round((float(start_seconds) + max(0.0, float(duration_seconds))) * 1000))
    return clip_wav_ms(src, dst, start_ms, end_ms)
