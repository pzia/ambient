from __future__ import annotations

import difflib
import fcntl
import os
import re
import signal
import select
import logging
import subprocess
import threading
import time
import uuid
import wave
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .asr_buffer import ASRBufferManager, ASRChunk
from .config import AppConfig
from .control import is_paused, status_path, restore_capture_runtime_state
from .providers import ProviderError
from .stt_backends import STTBackend, create_stt_backend
from .stt_routing import HybridSTTRouter
from .reprocessing import execute_audio_reprocess
from .stt_comparison import execute_stt_comparison_job
from .diarization import DiarizationBackend, apply_diarization_to_payload, create_diarization_backend
from .storage import (
    add_session_event,
    attach_stream_to_session,
    claim_job,
    close_audio_stream,
    close_session,
    close_stale_audio_streams,
    close_stale_open_sessions,
    create_session,
    defer_job,
    enqueue_audio_job,
    expire_jobs_detailed,
    fail_job,
    finish_job,
    get_session,
    ensure_database_ready,
    insert_transcription,
    mark_duplicate,
    queue_stats,
    recent_cross_source_segments,
    recent_same_source_segments,
    reconcile_session_speakers,
    recover_incomplete_jobs,
    recover_incomplete_batch_transcriptions,
    register_audio_stream,
    referenced_job_audio_paths,
    fail_job_missing_audio,
    requested_capture_exclusion_leases,
    activate_capture_exclusion_lease,
    maintain_capture_exclusion_leases,
    get_stt_mode,
    prune_ghost_sessions,
    protect_pending_speech_jobs,
    update_audio_reprocess_job, get_audio_reprocess_job, finalize_audio_reprocess_cancel,
    update_stt_comparison_job,
    requested_session_commands, complete_session_command,
    continue_session_transition, release_session_retention_lease,
    list_session_audio_archives,
)
from .streams import CaptureTarget, discover_capture_targets
from .util import atomic_json_write, now_iso
from .vad import EnergyVADSegmenter, SpeechSegment
from .voiceprints import process_transcription_voiceprints
from .observability import logger, log_event, configure_logging
from .retention import SessionAudioRetentionManager, retention_global_status
from .hallucination_guard import filter_response as filter_whisper_hallucinations
from .batch import batch_status, batch_schedule_mode, batch_window_open, enqueue_all_closed_sessions, run_one_pending_batch
from .storage import batch_pressure

from .daemon_state import DaemonState
from .daemon_sessions import SessionCoordinator
from .daemon_capture import FixedCaptureWorker, ManagedCapture, CaptureManager
from .daemon_processing import ProcessingWorker
from .daemon_batch import BatchWorker
from .document_jobs import DocumentWorker, recover_document_generation_jobs

LOG = logger("daemon")


















def cleanup_spool(cfg: AppConfig, coordinator: SessionCoordinator | None = None) -> int:
    spool = cfg.audio.temp_root / "spool"
    spool.mkdir(parents=True, exist_ok=True, mode=0o700)
    removed = 0
    for item in expire_jobs_detailed(cfg.storage.database_path):
        path = Path(str(item.get("audio_path") or ""))
        if path.exists():
            path.unlink(missing_ok=True)
            removed += 1
        if coordinator and item.get("session_id"):
            coordinator.gap(
                int(item["session_id"]), stream_id=item.get("stream_id"), reason="retention-expired",
                detail={"job_id": item.get("job_id"), "audio_path": str(path)},
            )
    cutoff = time.time() - cfg.audio.max_temp_age_minutes * 60
    referenced = referenced_job_audio_paths(cfg.storage.database_path)
    for path in spool.glob("*.wav"):
        try:
            # Un WAV possédé par un job pending/running n'est jamais supprimé par
            # le GC générique. L'expiration du job est l'unique propriétaire de sa suppression.
            if str(path) in referenced:
                continue
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
                log_event(LOG, logging.INFO, "spool-orphan-removed", audio_path=str(path))
        except FileNotFoundError:
            pass
    return removed


def spool_bytes(cfg: AppConfig) -> int:
    spool = cfg.audio.temp_root / "spool"
    total = 0
    for path in spool.glob("*.wav"):
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            pass
    return total


def _write_wav(path: Path, pcm: bytes, cfg: AppConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(cfg.audio.channels)
        wav.setsampwidth(2)
        wav.setframerate(cfg.audio.sample_rate)
        wav.writeframes(pcm)


def sync_capture_exclusion_gate(cfg: AppConfig, exclusion_gate: threading.Event, asr_buffers: ASRBufferManager, state: DaemonState) -> bool:
    """Synchronise les leases API avec la gate locale du daemon.

    Invariant critique: la gate est posée et les buffers sont abandonnés AVANT
    l'ACK `active` visible par l'API.
    """
    requested = requested_capture_exclusion_leases(cfg.storage.database_path)
    if requested:
        if not exclusion_gate.is_set():
            exclusion_gate.set()
            discarded = asr_buffers.discard_all()
            state.set("capture_exclusion", {"active": True, "reason": "speaker-preview", "discarded_asr_buffers": discarded})
            log_event(LOG, logging.INFO, "capture-exclusion-active", reason="speaker-preview", discarded_asr_buffers=discarded)
        for lease in requested:
            activate_capture_exclusion_lease(cfg.storage.database_path, str(lease["id"]))
    must_gate = maintain_capture_exclusion_leases(cfg.storage.database_path)
    if not must_gate and exclusion_gate.is_set():
        exclusion_gate.clear()
        state.set("capture_exclusion", {"active": False})
        log_event(LOG, logging.INFO, "capture-exclusion-released", reason="speaker-preview")
    return exclusion_gate.is_set()


def sync_session_commands(cfg: AppConfig, coordinator: SessionCoordinator, asr_buffers: ASRBufferManager) -> int:
    handled=0
    for cmd in requested_session_commands(cfg.storage.database_path):
        cid=str(cmd["id"]); payload=cmd.get("payload") or {}; action=str(cmd.get("action") or "create")
        lease_id=str(payload.get("retention_lease_id") or "")
        try:
            if bool(payload.get("replace_active")) and coordinator.session_id is not None:
                asr_buffers.flush_all(reason="explicit-session-boundary")
            if action == "continue":
                result=coordinator.explicit_continue(
                    session_id=int(payload.get("session_id")),
                    replace_active=bool(payload.get("replace_active")),
                    continued_at=datetime.now().astimezone(),
                )
                complete_session_command(cfg.storage.database_path,cid,result=result)
                log_event(LOG,logging.INFO,"session-explicit-continued",command_id=cid,session_id=result["id"],replaced_session_id=result.get("replaced_session_id"))
            else:
                result=coordinator.explicit_create(
                    title=(str(payload.get("title")).strip() if payload.get("title") else None),
                    replace_active=bool(payload.get("replace_active")),
                    started_at=datetime.now().astimezone(),
                )
                complete_session_command(cfg.storage.database_path,cid,result=result)
                log_event(LOG,logging.INFO,"session-explicit-created",command_id=cid,session_id=result["id"],replaced_session_id=result.get("replaced_session_id"))
        except Exception as exc:
            complete_session_command(cfg.storage.database_path,cid,error=str(exc))
            log_event(LOG,logging.WARNING,"session-command-failed",command_id=cid,action=action,error=str(exc))
        finally:
            if lease_id:
                try:
                    release_session_retention_lease(cfg.storage.database_path, lease_id)
                except Exception:
                    pass
        handled+=1
    return handled


def run_daemon(cfg: AppConfig) -> int:
    configure_logging()
    cfg.audio.temp_root.mkdir(parents=True, exist_ok=True, mode=0o700)

    # Acquire the single-daemon lock *before* mutating persistent recovery state.
    # A second process must never reinterpret work owned by a still-running daemon
    # as orphaned work.
    lock_path = cfg.audio.temp_root / "daemon.lock"
    lock_handle = lock_path.open("w")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        lock_handle.close()
        raise RuntimeError("Un daemon ambient-transcriber est déjà actif") from exc

    ensure_database_ready(cfg.storage.database_path)
    capture_recovery = restore_capture_runtime_state(cfg)
    recover_incomplete_jobs(cfg.storage.database_path)
    batch_recovery = recover_incomplete_batch_transcriptions(cfg.storage.database_path)
    document_recovery = recover_document_generation_jobs(cfg.storage.database_path)
    close_stale_open_sessions(cfg.storage.database_path)
    close_stale_audio_streams(cfg.storage.database_path)

    stop_event = threading.Event()
    state = DaemonState()
    state.set("capture_recovery", capture_recovery)
    state.set("batch_recovery", batch_recovery)
    state.set("document_recovery", {"recovered": document_recovery})
    provider = create_stt_backend(cfg)
    diarizer = create_diarization_backend(cfg)
    router = HybridSTTRouter(cfg, provider)
    state.set("provider", provider.snapshot())
    state.set("stt_backend", provider.snapshot())
    state.set("diarization_backend", diarizer.snapshot())
    state.set("stt_routing", router.snapshot())
    state.set("stt_mode", get_stt_mode(cfg.storage.database_path))
    coordinator = SessionCoordinator(cfg, state)
    retention = SessionAudioRetentionManager(cfg)
    state.set("audio_retention", retention_global_status(cfg))
    cleanup_spool(cfg, coordinator)

    def request_stop(signum, frame) -> None:  # type: ignore[no-untyped-def]
        stop_event.set()

    old_int = signal.signal(signal.SIGINT, request_stop)
    old_term = signal.signal(signal.SIGTERM, request_stop)

    def enqueue_chunk(session_id: int, target: CaptureTarget, stream_id: int, chunk: ASRChunk) -> None:
        spool = cfg.audio.temp_root / "spool"
        audio_path = spool / f"{uuid.uuid4().hex}.wav"
        max_bytes = max(1, cfg.audio.max_temp_mb) * 1024 * 1024
        if spool_bytes(cfg) + len(chunk.pcm) + 44 > max_bytes:
            state.error(f"spool quota dépassé ({cfg.audio.max_temp_mb} MiB), chunk ASR abandonné")
            state.inc("dropped_segments")
            coordinator.gap(
                session_id, stream_id=stream_id, reason="spool-quota",
                detail={"target": target.key, "started_at": chunk.started_at.isoformat(timespec="milliseconds")},
            )
            return
        _write_wav(audio_path, chunk.pcm, cfg)
        stt_mode = get_stt_mode(cfg.storage.database_path)
        expires = None if stt_mode == "record-only" else (datetime.now().astimezone() + timedelta(minutes=cfg.audio.max_temp_age_minutes))
        payload = {
            "audio_path": str(audio_path),
            "source_kind": target.kind,
            "source_node": target.endpoint_name,
            "capture_source": target.capture_source,
            "stream_id": stream_id,
            "device_key": target.device_key,
            "direction": target.direction,
            "capture_started_at": chunk.started_at.isoformat(timespec="milliseconds"),
            "capture_ended_at": chunk.ended_at.isoformat(timespec="milliseconds"),
            "fresh_started_at": chunk.fresh_started_at.isoformat(timespec="milliseconds"),
            "fresh_ended_at": chunk.fresh_ended_at.isoformat(timespec="milliseconds"),
            "speech_frames": chunk.speech_frames,
            "total_frames": chunk.total_frames,
            "forced_max_duration": chunk.forced_max_duration,
            "leading_overlap_ms": chunk.leading_overlap_ms,
            "trailing_overlap_ms": 0,
            "asr_context_bridge_ms": chunk.context_bridge_ms,
            "asr_fresh_duration_ms": chunk.fresh_duration_ms,
            "asr_input_duration_ms": chunk.input_duration_ms,
            "asr_vad_region_count": chunk.vad_region_count,
            "asr_buffer_wait_ms": chunk.buffer_wait_ms,
            "asr_flush_reason": chunk.flush_reason,
        }
        job_id = enqueue_audio_job(
            cfg.storage.database_path,
            session_id=session_id,
            expires_at=expires.isoformat(timespec="seconds") if expires is not None else None,
            payload=payload,
        )
        add_session_event(
            cfg.storage.database_path,
            session_id=session_id,
            stream_id=stream_id,
            event_type="asr_chunk_enqueued",
            occurred_at=chunk.fresh_ended_at.isoformat(timespec="milliseconds"),
            detail={
                "job_id": job_id,
                "flush_reason": chunk.flush_reason,
                "fresh_duration_ms": chunk.fresh_duration_ms,
                "input_duration_ms": chunk.input_duration_ms,
                "vad_region_count": chunk.vad_region_count,
                "leading_overlap_ms": chunk.leading_overlap_ms,
                "context_bridge_ms": chunk.context_bridge_ms,
                "buffer_wait_ms": chunk.buffer_wait_ms,
            },
        )
        state.inc("audio_segments")
        state.inc("asr_chunks")

    asr_buffers = ASRBufferManager(cfg.audio, enqueue_chunk)
    exclusion_gate = threading.Event()

    def on_segment(target: CaptureTarget, stream_id: int, segment: SpeechSegment) -> None:
        # La session démarre dès la première région VAD, même si le STT attend encore
        # quelques secondes pour accumuler davantage de contexte.
        session_id = coordinator.touch(target, stream_id, segment.started_at)
        retention.backfill_first_segment(session_id, stream_id, source_kind=target.kind, source_node=target.endpoint_name, pcm=segment.pcm, started_at=segment.started_at, ended_at=segment.ended_at)
        state.inc("vad_regions")
        asr_buffers.add(session_id, target, stream_id, segment)

    def on_pcm(target: CaptureTarget, stream_id: int, frame: bytes, timestamp: datetime) -> None:
        # N'archive pas tous les endpoints silencieux du poste : un stream commence
        # à être retenu après sa première région VAD et son rattachement à la session.
        session_id = coordinator.session_id if stream_id in coordinator.stream_ids else None
        retention.append_frame(session_id, stream_id, source_kind=target.kind, source_node=target.endpoint_name, pcm=frame, timestamp=timestamp)

    def on_stream_closed(target: CaptureTarget, stream_id: int) -> None:
        asr_buffers.flush_stream(stream_id, reason="stream-close")
        retention.close_stream(stream_id)

    manager = CaptureManager(cfg, stop_event, state, coordinator, on_segment, on_stream_closed, exclusion_gate, on_pcm)
    processors = [ProcessingWorker(cfg, stop_event, state, provider, diarizer, router) for _ in range(max(1, cfg.daemon.processing_workers))]
    batch_worker = BatchWorker(cfg, stop_event, state)
    document_worker = DocumentWorker(cfg, stop_event, state)
    manager.start()
    for thread in processors:
        thread.start()
    batch_worker.start()
    document_worker.start()

    try:
        last_cleanup = 0.0
        last_status = 0.0
        while not stop_event.is_set():
            now_mono = time.monotonic()
            sync_capture_exclusion_gate(cfg, exclusion_gate, asr_buffers, state)
            paused = is_paused(cfg)
            state.set("paused", paused)
            sync_session_commands(cfg, coordinator, asr_buffers)
            coordinator.maybe_close_idle()
            asr_buffers.flush_due()
            state.set("asr_buffers", asr_buffers.snapshot())
            if now_mono - last_cleanup >= 60:
                cleanup_spool(cfg, coordinator)
                retention.gc()
                state.set("audio_retention", retention_global_status(cfg))
                pruned = prune_ghost_sessions(cfg.storage.database_path)
                if pruned:
                    log_event(LOG, logging.INFO, "ghost-sessions-pruned", count=pruned)
                last_cleanup = now_mono
            if now_mono - last_status >= max(0.2, cfg.daemon.status_interval_seconds):
                state.set("provider", provider.snapshot())
                state.set("stt_backend", provider.snapshot())
                state.set("diarization_backend", diarizer.snapshot())
                state.set("stt_mode", get_stt_mode(cfg.storage.database_path))
                state.set("stt_routing", router.snapshot())
                state.set("batch", batch_status(cfg))
                snap = state.snapshot()
                snap["updated_at"] = now_iso()
                snap["queue"] = queue_stats(cfg.storage.database_path)
                snap["temp_audio_files"] = len(list((cfg.audio.temp_root / "spool").glob("*.wav")))
                snap["temp_audio_bytes"] = spool_bytes(cfg)
                atomic_json_write(status_path(cfg), snap)
                last_status = now_mono
            stop_event.wait(0.25)
    finally:
        stop_event.set()
        manager.join(timeout=8)
        retention.close_all()
        asr_buffers.flush_all(reason="shutdown")
        for thread in processors:
            thread.join(timeout=2)
        batch_worker.join(timeout=2)
        coordinator.close()
        final = state.snapshot()
        final.update({"running": False, "stopped_at": now_iso(), "queue": queue_stats(cfg.storage.database_path)})
        atomic_json_write(status_path(cfg), final)
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
        lock_handle.close()
    return 0
