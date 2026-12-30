from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import threading
import time
from typing import Callable, Any

from .config import AudioConfig
from .vad import SpeechSegment


@dataclass(slots=True)
class ASRChunk:
    pcm: bytes
    started_at: datetime
    ended_at: datetime
    fresh_started_at: datetime
    fresh_ended_at: datetime
    speech_frames: int
    total_frames: int
    vad_region_count: int
    leading_overlap_ms: int
    context_bridge_ms: int
    fresh_duration_ms: int
    input_duration_ms: int
    buffer_wait_ms: int
    flush_reason: str
    forced_max_duration: bool


@dataclass(slots=True)
class _Tail:
    pcm: bytes
    started_at: datetime
    ended_at: datetime


class ASRBuffer:
    """Agrège plusieurs régions VAD avant un unique appel STT.

    Le VAD indique où se trouve la parole ; il ne décide plus à lui seul de la
    granularité ASR. Les overlaps déjà présents dans les régions VAD sont
    supprimés avant agrégation, puis un seul overlap de contexte est ajouté entre
    deux *chunks ASR* successifs lorsque la continuité temporelle le permet.
    """

    def __init__(self, cfg: AudioConfig) -> None:
        self.cfg = cfg
        self.frame_ms = max(1, int(cfg.frame_ms))
        samples_per_frame = max(1, int(cfg.sample_rate) * self.frame_ms // 1000)
        self.frame_bytes = samples_per_frame * max(1, int(cfg.channels)) * 2
        self.bytes_per_second = max(1, int(cfg.sample_rate) * max(1, int(cfg.channels)) * 2)
        self.reset()
        self.previous_tail: _Tail | None = None
        self.previous_fresh_end: datetime | None = None

    def reset(self) -> None:
        self.pcm = bytearray()
        self.started_at: datetime | None = None
        self.ended_at: datetime | None = None
        self.speech_frames = 0
        self.total_frames = 0
        self.vad_region_count = 0
        self.first_received_monotonic: float | None = None
        self.last_received_monotonic: float | None = None

    def _duration_ms(self) -> int:
        return round(len(self.pcm) / self.bytes_per_second * 1000)

    def _threshold_idle_seconds(self) -> float:
        duration = self._duration_ms() / 1000.0
        if duration >= max(0.1, float(self.cfg.asr_min_chunk_seconds)):
            return max(0.1, float(self.cfg.asr_flush_idle_seconds))
        return max(float(self.cfg.asr_flush_idle_seconds), float(self.cfg.asr_short_flush_idle_seconds), 0.1)

    def _trim_segment(self, segment: SpeechSegment, trim_ms: int) -> tuple[bytes, datetime, int, int]:
        trim_frames = max(0, min(segment.total_frames, round(trim_ms / self.frame_ms)))
        trim_bytes = min(len(segment.pcm), trim_frames * self.frame_bytes)
        pcm = segment.pcm[trim_bytes:]
        started_at = segment.started_at + timedelta(milliseconds=trim_frames * self.frame_ms)
        total_frames = max(0, segment.total_frames - trim_frames)
        # fresh_speech_frames exclut déjà l'ancre acoustique historique.
        speech_frames = min(total_frames, max(0, int(segment.fresh_speech_frames or segment.speech_frames)))
        return pcm, started_at, total_frames, speech_frames

    def _flush_before_new_region(self, new_started_at: datetime) -> bool:
        if self.ended_at is None:
            return False
        gap = (new_started_at - self.ended_at).total_seconds()
        return gap >= self._threshold_idle_seconds()

    def add(self, segment: SpeechSegment, *, received_monotonic: float | None = None) -> list[ASRChunk]:
        now_mono = time.monotonic() if received_monotonic is None else received_monotonic
        emitted: list[ASRChunk] = []

        # Retirer l'overlap VAD explicite. Une seconde correction temporelle ci-dessous
        # élimine aussi un éventuel pré-roll qui chevaucherait déjà le buffer courant.
        pcm, started_at, total_frames, speech_frames = self._trim_segment(segment, int(segment.leading_overlap_ms or 0))
        if not pcm or total_frames <= 0:
            return emitted
        ended_at = started_at + timedelta(milliseconds=total_frames * self.frame_ms)

        if self.pcm and self._flush_before_new_region(started_at):
            chunk = self.flush(reason="idle-gap", now_monotonic=now_mono)
            if chunk:
                emitted.append(chunk)

        if self.pcm and self.ended_at is not None:
            gap_ms = round((started_at - self.ended_at).total_seconds() * 1000)
            if gap_ms < 0:
                # Chevauchement résiduel (pré-roll ou arrondi) : ne jamais envoyer
                # deux fois le même PCM au sein d'un chunk ASR frais.
                extra_trim_ms = min(-gap_ms, round(len(pcm) / self.bytes_per_second * 1000))
                extra_frames = max(0, round(extra_trim_ms / self.frame_ms))
                extra_bytes = min(len(pcm), extra_frames * self.frame_bytes)
                pcm = pcm[extra_bytes:]
                started_at += timedelta(milliseconds=extra_frames * self.frame_ms)
                total_frames = max(0, total_frames - extra_frames)
                speech_frames = min(speech_frames, total_frames)
                if not pcm or total_frames <= 0:
                    return emitted
                ended_at = started_at + timedelta(milliseconds=total_frames * self.frame_ms)
                gap_ms = round((started_at - self.ended_at).total_seconds() * 1000)
            if gap_ms > self.frame_ms:
                # Préserver la timeline réelle entre deux régions rapprochées, même
                # si le VAD n'a pas conservé tout le silence intermédiaire.
                silence_frames = max(0, round(gap_ms / self.frame_ms))
                self.pcm.extend(b"\x00" * (silence_frames * self.frame_bytes))
                self.total_frames += silence_frames
                self.ended_at = self.ended_at + timedelta(milliseconds=silence_frames * self.frame_ms)

        max_ms = round(max(1.0, float(self.cfg.asr_max_chunk_seconds)) * 1000)
        incoming_ms = round(len(pcm) / self.bytes_per_second * 1000)
        if self.pcm and self._duration_ms() + incoming_ms > max_ms:
            chunk = self.flush(reason="max-before-region", now_monotonic=now_mono)
            if chunk:
                emitted.append(chunk)

        if self.started_at is None:
            self.started_at = started_at
            self.first_received_monotonic = now_mono
        self.pcm.extend(pcm)
        self.ended_at = ended_at
        self.speech_frames += speech_frames
        self.total_frames += total_frames
        self.vad_region_count += 1
        self.last_received_monotonic = now_mono

        duration_s = self._duration_ms() / 1000.0
        min_seconds = max(0.1, float(self.cfg.asr_min_chunk_seconds))
        max_seconds = max(min_seconds, float(self.cfg.asr_max_chunk_seconds))
        target = min(max_seconds, max(min_seconds, float(self.cfg.asr_target_chunk_seconds)))
        if duration_s >= max_seconds - (self.frame_ms / 1000.0):
            chunk = self.flush(reason="max", now_monotonic=now_mono)
            if chunk:
                emitted.append(chunk)
        elif duration_s >= target:
            chunk = self.flush(reason="target", now_monotonic=now_mono)
            if chunk:
                emitted.append(chunk)
        return emitted

    def flush_due(self, *, now_monotonic: float | None = None) -> ASRChunk | None:
        if not self.pcm or self.last_received_monotonic is None:
            return None
        now = time.monotonic() if now_monotonic is None else now_monotonic
        if now - self.last_received_monotonic < self._threshold_idle_seconds():
            return None
        reason = "idle" if self._duration_ms() >= round(float(self.cfg.asr_min_chunk_seconds) * 1000) else "short-idle"
        return self.flush(reason=reason, now_monotonic=now)

    def flush(self, *, reason: str, now_monotonic: float | None = None) -> ASRChunk | None:
        if not self.pcm or self.started_at is None or self.ended_at is None:
            return None
        now = time.monotonic() if now_monotonic is None else now_monotonic
        fresh_pcm = bytes(self.pcm)
        fresh_start = self.started_at
        fresh_end = self.ended_at
        fresh_ms = round(len(fresh_pcm) / self.bytes_per_second * 1000)
        wait_ms = 0 if self.first_received_monotonic is None else max(0, round((now - self.first_received_monotonic) * 1000))

        context_pcm = b""
        context_overlap_ms = 0
        bridge_ms = 0
        chunk_start = fresh_start
        max_ms = round(max(1.0, float(self.cfg.asr_max_chunk_seconds)) * 1000)
        if self.previous_tail is not None and self.previous_fresh_end is not None:
            gap_ms = round((fresh_start - self.previous_fresh_end).total_seconds() * 1000)
            max_gap = max(0, int(self.cfg.asr_context_max_gap_ms))
            if 0 <= gap_ms <= max_gap:
                bridge_ms = gap_ms
                available_ms = max(0, max_ms - fresh_ms - bridge_ms)
                configured_ms = max(0, int(self.cfg.asr_context_overlap_ms))
                context_overlap_ms = min(configured_ms, available_ms, round(len(self.previous_tail.pcm) / self.bytes_per_second * 1000))
                if context_overlap_ms > 0:
                    context_frames = max(0, round(context_overlap_ms / self.frame_ms))
                    context_bytes = context_frames * self.frame_bytes
                    context_pcm = self.previous_tail.pcm[-context_bytes:] if context_bytes else b""
                    context_overlap_ms = round(len(context_pcm) / self.bytes_per_second * 1000)
                    chunk_start = fresh_start - timedelta(milliseconds=context_overlap_ms + bridge_ms)
                else:
                    bridge_ms = 0
            else:
                bridge_ms = 0

        if context_pcm:
            bridge_frames = max(0, round(bridge_ms / self.frame_ms))
            bridge_pcm = b"\x00" * (bridge_frames * self.frame_bytes)
            input_pcm = context_pcm + bridge_pcm + fresh_pcm
        else:
            input_pcm = fresh_pcm
            bridge_ms = 0
            context_overlap_ms = 0
            chunk_start = fresh_start

        input_ms = round(len(input_pcm) / self.bytes_per_second * 1000)
        total_frames = round(len(input_pcm) / self.frame_bytes)
        chunk = ASRChunk(
            pcm=input_pcm,
            started_at=chunk_start,
            ended_at=fresh_end,
            fresh_started_at=fresh_start,
            fresh_ended_at=fresh_end,
            speech_frames=self.speech_frames,
            total_frames=total_frames,
            vad_region_count=self.vad_region_count,
            leading_overlap_ms=context_overlap_ms,
            context_bridge_ms=bridge_ms,
            fresh_duration_ms=fresh_ms,
            input_duration_ms=input_ms,
            buffer_wait_ms=wait_ms,
            flush_reason=reason,
            forced_max_duration=reason.startswith("max"),
        )

        # Le prochain chunk reçoit uniquement une queue du contenu *frais* : jamais
        # un overlap récursif provenant lui-même d'un chunk précédent.
        tail_ms = min(max(0, int(self.cfg.asr_context_overlap_ms)), fresh_ms)
        tail_frames = max(0, round(tail_ms / self.frame_ms))
        tail_bytes = tail_frames * self.frame_bytes
        tail_pcm = fresh_pcm[-tail_bytes:] if tail_bytes else b""
        tail_started = fresh_end - timedelta(milliseconds=round(len(tail_pcm) / self.bytes_per_second * 1000))
        self.previous_tail = _Tail(tail_pcm, tail_started, fresh_end) if tail_pcm else None
        self.previous_fresh_end = fresh_end
        self.reset()
        return chunk

    def discard(self) -> None:
        """Abandonne buffer et contexte sans créer de chunk ASR."""
        self.reset()
        self.previous_tail = None
        self.previous_fresh_end = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "buffered": bool(self.pcm),
            "fresh_duration_ms": self._duration_ms(),
            "vad_region_count": self.vad_region_count,
            "speech_ms": self.speech_frames * self.frame_ms,
            "idle_flush_seconds": self._threshold_idle_seconds() if self.pcm else None,
        }


@dataclass(slots=True)
class _ManagedBuffer:
    session_id: int
    target: Any
    stream_id: int
    buffer: ASRBuffer


class ASRBufferManager:
    """Gestion thread-safe des buffers ASR par stream de capture."""

    def __init__(
        self,
        cfg: AudioConfig,
        emit: Callable[[int, Any, int, ASRChunk], None],
    ) -> None:
        self.cfg = cfg
        self.emit = emit
        self.lock = threading.RLock()
        self.buffers: dict[int, _ManagedBuffer] = {}

    def add(self, session_id: int, target: Any, stream_id: int, segment: SpeechSegment) -> None:
        if not self.cfg.asr_buffer_enabled:
            # Mode legacy exact : la région VAD, y compris son overlap historique,
            # est envoyée telle quelle comme avant la V1.7.
            duration_ms = max(0, round((segment.ended_at - segment.started_at).total_seconds() * 1000))
            fresh_ms = max(0, duration_ms - int(segment.leading_overlap_ms or 0))
            chunk = ASRChunk(
                pcm=segment.pcm,
                started_at=segment.started_at,
                ended_at=segment.ended_at,
                fresh_started_at=segment.started_at + timedelta(milliseconds=int(segment.leading_overlap_ms or 0)),
                fresh_ended_at=segment.ended_at,
                speech_frames=segment.speech_frames,
                total_frames=segment.total_frames,
                vad_region_count=1,
                leading_overlap_ms=int(segment.leading_overlap_ms or 0),
                context_bridge_ms=0,
                fresh_duration_ms=fresh_ms,
                input_duration_ms=duration_ms,
                buffer_wait_ms=0,
                flush_reason="vad-direct",
                forced_max_duration=segment.forced_max_duration,
            )
            self.emit(session_id, target, stream_id, chunk)
            return
        with self.lock:
            managed = self.buffers.get(stream_id)
            if managed is None or managed.session_id != session_id:
                if managed is not None:
                    chunk = managed.buffer.flush(reason="session-switch")
                    if chunk:
                        self.emit(managed.session_id, managed.target, managed.stream_id, chunk)
                managed = _ManagedBuffer(session_id, target, stream_id, ASRBuffer(self.cfg))
                self.buffers[stream_id] = managed
            else:
                managed.target = target
            chunks = managed.buffer.add(segment)
            for chunk in chunks:
                self.emit(managed.session_id, managed.target, managed.stream_id, chunk)

    def flush_due(self) -> int:
        emitted = 0
        with self.lock:
            for managed in list(self.buffers.values()):
                chunk = managed.buffer.flush_due()
                if chunk:
                    self.emit(managed.session_id, managed.target, managed.stream_id, chunk)
                    emitted += 1
        return emitted

    def discard_all(self) -> int:
        """Abandonne atomiquement tous les buffers, notamment avant une preview."""
        with self.lock:
            count = len(self.buffers)
            for managed in self.buffers.values():
                managed.buffer.discard()
            self.buffers.clear()
            return count

    def flush_stream(self, stream_id: int, *, reason: str = "stream-close") -> bool:
        with self.lock:
            managed = self.buffers.pop(stream_id, None)
            if managed is None:
                return False
            chunk = managed.buffer.flush(reason=reason)
            if chunk:
                self.emit(managed.session_id, managed.target, managed.stream_id, chunk)
                return True
            return False

    def flush_all(self, *, reason: str = "shutdown") -> int:
        with self.lock:
            ids = list(self.buffers)
        return sum(1 for stream_id in ids if self.flush_stream(stream_id, reason=reason))

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {str(stream_id): managed.buffer.snapshot() for stream_id, managed in self.buffers.items()}
