from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .stt_backends import create_stt_backend
from .audio import analyze_wav
from .config import AppConfig
from .storage import (
    close_session,
    create_session,
    find_import_by_hash,
    ensure_database_ready,
    insert_transcription,
    register_import,
)
from .util import now_iso, run, secure_temp_dir, sha256_file


@dataclass(slots=True)
class MediaMetadata:
    path: str
    sha256: str
    format_name: str
    duration_seconds: float | None
    size_bytes: int
    streams: list[dict[str, Any]]
    tags: dict[str, Any]


def probe_media(path: Path) -> MediaMetadata:
    path = path.expanduser()
    if not path.is_file():
        raise FileNotFoundError(path)
    proc = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], timeout=60)
    payload = json.loads(proc.stdout)
    fmt = payload.get("format", {})
    duration_raw = fmt.get("duration")
    return MediaMetadata(
        path=str(path.resolve()), sha256=sha256_file(path), format_name=str(fmt.get("format_name", "")),
        duration_seconds=float(duration_raw) if duration_raw not in (None, "N/A") else None,
        size_bytes=path.stat().st_size, streams=list(payload.get("streams") or []), tags=dict(fmt.get("tags") or {}),
    )


def normalize_audio(source: Path, destination: Path, config: AppConfig) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "warning", "-y",
        "-i", str(source), "-vn", "-ac", str(config.audio.channels), "-ar", str(config.audio.sample_rate),
        "-c:a", "pcm_s16le", str(destination),
    ], timeout=1800)


def _creation_time(metadata: MediaMetadata) -> str | None:
    values: list[str] = []
    if metadata.tags.get("creation_time"):
        values.append(str(metadata.tags["creation_time"]))
    for stream in metadata.streams:
        tags = stream.get("tags") if isinstance(stream, dict) else None
        if isinstance(tags, dict) and tags.get("creation_time"):
            values.append(str(tags["creation_time"]))
    for value in values:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.astimezone()
            else:
                parsed = parsed.astimezone()
            return parsed.isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


def _audio_channels(metadata: MediaMetadata) -> int | None:
    for stream in metadata.streams:
        if stream.get("codec_type") == "audio":
            try:
                return int(stream.get("channels"))
            except (TypeError, ValueError):
                return None
    return None


def _origin(metadata: MediaMetadata) -> str:
    return "imported_video" if any(s.get("codec_type") == "video" for s in metadata.streams) else "imported_audio"


def import_probe(path: Path, config: AppConfig, *, keep_normalized: Path | None = None) -> dict[str, Any]:
    metadata = probe_media(path)
    holder = secure_temp_dir(prefix="import-")
    try:
        normalized = Path(holder.name) / "normalized.wav"
        normalize_audio(path, normalized, config)
        metrics = analyze_wav(normalized, config.audio.silence_rms_threshold)
        if keep_normalized:
            keep_normalized.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(normalized, keep_normalized)
        return {
            "ok": True, "source": asdict(metadata),
            "recorded_at": _creation_time(metadata),
            "normalized": {"temporary_path": str(normalized), "retained_path": str(keep_normalized) if keep_normalized else None, "metrics": asdict(metrics)},
        }
    finally:
        holder.cleanup()


def import_recording(path: Path, config: AppConfig, *, title: str | None = None, recorded_at: str | None = None) -> dict[str, Any]:
    path = path.expanduser().resolve()
    metadata = probe_media(path)
    ensure_database_ready(config.storage.database_path)
    duplicate = find_import_by_hash(config.storage.database_path, metadata.sha256)
    if duplicate:
        return {"ok": True, "duplicate": True, "session_id": duplicate.get("session_id"), "import_id": duplicate.get("id"), "source_hash": metadata.sha256}

    recorded = recorded_at or _creation_time(metadata) or now_iso()
    # Valider/normaliser une date fournie manuellement.
    try:
        parsed = datetime.fromisoformat(recorded.replace("Z", "+00:00"))
        recorded = (parsed if parsed.tzinfo else parsed.astimezone()).astimezone().isoformat(timespec="seconds")
    except ValueError as exc:
        raise ValueError(f"recorded_at invalide: {recorded}") from exc

    holder = secure_temp_dir(prefix="import-")
    try:
        normalized = Path(holder.name) / "normalized.wav"
        normalize_audio(path, normalized, config)
        metrics = analyze_wav(normalized, config.audio.silence_rms_threshold)
        client = create_stt_backend(config)
        if not client.ready():
            raise RuntimeError(f"Backend STT indisponible: {client.snapshot()}")
        response = client.transcribe(
            normalized, model=config.speech.model, language=config.speech.language,
            response_format=config.speech.response_format,
        )
        if not isinstance(response, dict):
            response = {"text": str(response), "segments": []}
        session_id = create_session(
            config.storage.database_path, origin=_origin(metadata), started_at=recorded,
            title=title or path.stem,
            metadata={"source_filename": path.name, "source_hash": metadata.sha256, "format": metadata.format_name},
        )
        ids = insert_transcription(
            config.storage.database_path, session_id=session_id, source_kind="imported_mixed",
            source_node=path.name, capture_started_at=recorded, payload=response,
            stt_engine=client.engine_name(),
        )
        ended_at = (datetime.fromisoformat(recorded) + timedelta(seconds=metadata.duration_seconds or 0)).isoformat(timespec="seconds")
        close_session(config.storage.database_path, session_id, ended_at=ended_at)
        import_id = register_import(
            config.storage.database_path, session_id=session_id, original_filename=path.name,
            media_type=metadata.format_name,
            duration_ms=round(metadata.duration_seconds * 1000) if metadata.duration_seconds is not None else None,
            channel_count=_audio_channels(metadata), recorded_at=recorded, source_hash=metadata.sha256,
        )
        return {
            "ok": True, "duplicate": False, "session_id": session_id, "import_id": import_id,
            "recorded_at": recorded, "source_hash": metadata.sha256, "segments": len(ids),
            "metrics": asdict(metrics), "source_untouched": True, "temporary_audio_deleted": True,
        }
    finally:
        holder.cleanup()
