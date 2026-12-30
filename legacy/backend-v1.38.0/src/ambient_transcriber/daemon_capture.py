from __future__ import annotations

import logging
import os
import select
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .config import AppConfig
from .control import is_paused
from .daemon_sessions import SessionCoordinator
from .daemon_state import DaemonState
from .observability import log_event, logger
from .storage import close_audio_stream, register_audio_stream
from .streams import CaptureTarget, discover_capture_targets
from .vad import EnergyVADSegmenter, SpeechSegment

LOG = logger("daemon.capture")


class FixedCaptureWorker(threading.Thread):
    def __init__(
        self,
        cfg: AppConfig,
        target: CaptureTarget,
        stream_id: int,
        global_stop: threading.Event,
        state: DaemonState,
        on_segment: Callable[[CaptureTarget, int, SpeechSegment], None],
        on_pcm: Callable[[CaptureTarget, int, bytes, datetime], None] | None = None,
        exclusion_gate: threading.Event | None = None,
    ) -> None:
        super().__init__(name=f"capture-{target.direction}-{stream_id}", daemon=True)
        self.cfg = cfg
        self.target = target
        self.stream_id = stream_id
        self.global_stop = global_stop
        self.local_stop = threading.Event()
        self.state = state
        self.on_segment = on_segment
        self.on_pcm = on_pcm
        self.exclusion_gate = exclusion_gate or threading.Event()
        self.segmenter = EnergyVADSegmenter(cfg.audio)
        self.stalled = False
        self.last_pcm_monotonic = time.monotonic()
        self._gate_was_active = False
        self.process: subprocess.Popen[bytes] | None = None

    @property
    def frame_bytes(self) -> int:
        samples = self.cfg.audio.sample_rate * self.cfg.audio.frame_ms // 1000
        return samples * self.cfg.audio.channels * 2

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process and self.process.poll() is None else None

    def request_stop(self) -> None:
        self.local_stop.set()

    def stopping(self) -> bool:
        return self.global_stop.is_set() or self.local_stop.is_set()

    def _spawn(self) -> subprocess.Popen[bytes]:
        command = [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
            "-f", "pulse", "-i", self.target.capture_source,
            "-ac", str(self.cfg.audio.channels), "-ar", str(self.cfg.audio.sample_rate),
            "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
        ]
        env = os.environ.copy()
        env["PULSE_PROP"] = (
            "application.name=ambient-transcriber "
            "application.id=org.ambient-transcriber "
            f"media.name=ambient-transcriber:{self.stream_id}"
        )
        return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=env)

    def _stop_process(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.process = None

    def _read_exact(self, size: int) -> bytes:
        if not self.process or not self.process.stdout:
            return b""
        chunks: list[bytes] = []
        remaining = size
        stall = max(1.0, float(self.cfg.audio.capture_stall_seconds))
        fd = self.process.stdout.fileno()
        while remaining > 0 and not self.stopping():
            ready, _, _ = select.select([fd], [], [], min(1.0, stall))
            if not ready:
                if self.process.poll() is not None:
                    break
                if time.monotonic() - self.last_pcm_monotonic >= stall:
                    self.stalled = True
                    log_event(LOG, logging.WARNING, "capture-stalled", stream_id=self.stream_id, target=self.target.key,
                              pid=self.pid, stall_seconds=round(time.monotonic()-self.last_pcm_monotonic,3))
                    self.state.inc("capture_stalls")
                    break
                continue
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            self.last_pcm_monotonic = time.monotonic()
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _flush(self) -> None:
        if self.exclusion_gate.is_set():
            self.segmenter.reset()
            return
        segment = self.segmenter.flush()
        if segment:
            self.on_segment(self.target, self.stream_id, segment)

    def run(self) -> None:
        try:
            self.process = self._spawn()
            self.state.capture_stream(self.target.key, {
                **self.target.as_dict(), "stream_id": self.stream_id, "pid": self.pid, "status": "capturing"
            })
            while not self.stopping():
                if is_paused(self.cfg):
                    self.global_stop.wait(0.25)
                    continue
                frame = self._read_exact(self.frame_bytes)
                if len(frame) != self.frame_bytes:
                    if not self.stopping():
                        rc = self.process.poll() if self.process else None
                        self.state.error(f"{self.target.key}: flux interrompu (rc={rc})")
                    break
                if self.exclusion_gate.is_set():
                    if not self._gate_was_active:
                        self.segmenter.reset()
                        self._gate_was_active = True
                    continue
                if self._gate_was_active:
                    # repartir sans pré-roll/context provenant de la preview
                    self.segmenter.reset()
                    self._gate_was_active = False
                timestamp = datetime.now().astimezone()
                if self.on_pcm is not None:
                    self.on_pcm(self.target, self.stream_id, frame, timestamp)
                for segment in self.segmenter.feed(frame, timestamp):
                    self.on_segment(self.target, self.stream_id, segment)
        except Exception as exc:
            if not self.stopping():
                self.state.error(f"{self.target.key}: capture: {exc}")
        finally:
            self._flush()
            self._stop_process()

@dataclass
class ManagedCapture:
    target: CaptureTarget
    stream_id: int
    worker: FixedCaptureWorker
    missing_since: float | None = None

class CaptureManager(threading.Thread):
    def __init__(
        self,
        cfg: AppConfig,
        stop_event: threading.Event,
        state: DaemonState,
        coordinator: SessionCoordinator,
        on_segment: Callable[[CaptureTarget, int, SpeechSegment], None],
        on_stream_closed: Callable[[CaptureTarget, int], None] | None = None,
        exclusion_gate: threading.Event | None = None,
        on_pcm: Callable[[CaptureTarget, int, bytes, datetime], None] | None = None,
    ) -> None:
        super().__init__(name="capture-manager", daemon=True)
        self.cfg = cfg
        self.stop_event = stop_event
        self.state = state
        self.coordinator = coordinator
        self.on_segment = on_segment
        self.on_stream_closed = on_stream_closed
        self.on_pcm = on_pcm
        self.exclusion_gate = exclusion_gate or threading.Event()
        self.managed: dict[str, ManagedCapture] = {}

    def _capture_pids(self) -> set[int]:
        return {pid for item in self.managed.values() if (pid := item.worker.pid) is not None}

    def _start(self, target: CaptureTarget) -> None:
        stream_key = f"{target.key}:{uuid.uuid4().hex}"
        stream_id = register_audio_stream(
            self.cfg.storage.database_path,
            stream_key=stream_key,
            endpoint_key=target.key,
            device_key=target.device_key,
            device_label=target.device_label,
            direction=target.direction,
            kind=target.kind,
            node_name=target.endpoint_name,
            reasons=target.reasons,
            applications=target.applications,
            metadata={"capture_source": target.capture_source, "properties": target.properties},
        )
        worker = FixedCaptureWorker(self.cfg, target, stream_id, self.stop_event, self.state, self.on_segment, self.on_pcm, self.exclusion_gate)
        self.managed[target.key] = ManagedCapture(target=target, stream_id=stream_id, worker=worker)
        worker.start()
        self.state.inc("stream_opens")
        log_event(LOG, logging.INFO, "capture-started", stream_id=stream_id, target=target.key, pid=worker.pid, serial=target.properties.get("object.serial"))

    def _stop_capture(self, key: str) -> None:
        item = self.managed.pop(key, None)
        if item is None:
            return
        item.worker.request_stop()
        item.worker.join(timeout=4)
        if self.on_stream_closed is not None:
            self.on_stream_closed(item.target, item.stream_id)
        close_audio_stream(self.cfg.storage.database_path, item.stream_id)
        self.coordinator.stream_closed(item.target, item.stream_id)
        self.state.capture_stream(key, None)
        self.state.inc("stream_closes")

    def run(self) -> None:
        while not self.stop_event.is_set():
            if is_paused(self.cfg):
                for key in list(self.managed):
                    self._stop_capture(key)
                self.stop_event.wait(0.25)
                continue
            try:
                desired = {item.key: item for item in discover_capture_targets(self.cfg, ignore_pids=self._capture_pids())}
                now = time.monotonic()
                # D'abord ouvrir les nouvelles cibles : le grace period sur les anciennes
                # crée un recouvrement lors d'un switch de default/device.
                for key, target in desired.items():
                    current = self.managed.get(key)
                    if current is None:
                        self._start(target)
                    elif (not current.worker.is_alive()) or current.target.capture_source != target.capture_source or current.target.device_key != target.device_key or current.target.properties.get("object.serial") != target.properties.get("object.serial"):
                        reason = "stalled" if current.worker.stalled else ("worker-dead" if not current.worker.is_alive() else "endpoint-changed")
                        old_stream_id = current.stream_id
                        self._stop_capture(key)
                        self.stop_event.wait(max(0.0, float(self.cfg.audio.capture_restart_cooldown_seconds)))
                        self._start(target)
                        self.state.inc("capture_restarts")
                        log_event(LOG, logging.WARNING if reason == "stalled" else logging.INFO, "capture-restarted", target=key, old_stream_id=old_stream_id, reason=reason)
                    else:
                        current.missing_since = None
                        # Les clients/reasons peuvent évoluer sans changer l'endpoint.
                        # Mettre à jour le contexte utilisé par les prochains segments
                        # sans interrompre la capture.
                        current.target = target
                        current.worker.target = target
                for key, item in list(self.managed.items()):
                    if key in desired:
                        continue
                    if item.missing_since is None:
                        item.missing_since = now
                    elif now - item.missing_since >= self.cfg.daemon.stream_close_grace_seconds:
                        self._stop_capture(key)
            except Exception as exc:
                self.state.error(f"découverte streams: {exc}")
            self.stop_event.wait(max(0.2, self.cfg.daemon.stream_discovery_seconds))
        for key in list(self.managed):
            self._stop_capture(key)
