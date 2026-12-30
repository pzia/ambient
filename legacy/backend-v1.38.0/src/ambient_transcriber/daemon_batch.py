from __future__ import annotations

import threading
import time

from .batch import batch_schedule_mode, batch_window_open, enqueue_all_closed_sessions, run_one_pending_batch
from .batch_cleanup import run_one_pending_batch_cleanup
from .config import AppConfig
from .daemon_state import DaemonState
from .storage import batch_pressure  # compatibility export; see _pressure_blocks

class BatchWorker(threading.Thread):
    """Worker offline basse priorité pour les sessions déjà fermées."""

    def __init__(self, cfg: AppConfig, stop_event: threading.Event, state: "DaemonState") -> None:
        super().__init__(daemon=True, name="ambient-batch")
        self.cfg = cfg
        self.stop_event = stop_event
        self.state = state
        self._last_scan = 0.0

    def _pressure_blocks(self) -> bool:
        # Une plage unrestricted autorise explicitement le batch malgré activité live/queue.
        if batch_schedule_mode(self.cfg) == "unrestricted":
            return False
        # Resolve through the historical daemon facade at call time so existing
        # instrumentation/tests patching ``ambient_transcriber.daemon.batch_pressure``
        # continue to observe the worker after CCR-051 modularization.
        from . import daemon as daemon_facade
        pressure = daemon_facade.batch_pressure(self.cfg.storage.database_path)
        if bool(self.cfg.batch.pause_when_live_session_open) and int(pressure.get("open_sessions", 0)) > 0:
            return True
        if bool(self.cfg.batch.require_idle_processing_queue) and int(pressure.get("processing_jobs", 0)) > 0:
            return True
        return False

    def _should_yield(self) -> bool:
        if self.stop_event.is_set():
            return True
        if not batch_window_open(self.cfg):
            return True
        return self._pressure_blocks()

    def run(self) -> None:
        while not self.stop_event.is_set():
            if not bool(self.cfg.batch.enabled):
                self.stop_event.wait(1.0)
                continue
            now_mono = time.monotonic()
            if bool(self.cfg.batch.auto_enqueue_closed_sessions) and (now_mono - self._last_scan >= max(5.0, float(self.cfg.batch.scan_interval_seconds))):
                try:
                    enqueue_all_closed_sessions(self.cfg, force=False, limit=max(1, int(self.cfg.batch.max_enqueue_per_scan)))
                except Exception as exc:
                    self.state.error(f"batch enqueue: {exc}")
                self._last_scan = now_mono
            # Les jobs explicitement `run_now` contournent uniquement le scheduler
            # et les deux garde-fous d'activité; ils restent soumis à batch.enabled
            # et aux règles d'intégrité/concurrence du worker.
            try:
                immediate = run_one_pending_batch(self.cfg, run_now_only=True)
                if immediate is not None:
                    if not immediate.get("yielded") and not immediate.get("cancelled"):
                        self.state.inc("batch_transcriptions")
                    continue
            except Exception as exc:
                self.state.error(f"batch run-now: {exc}")
                self.stop_event.wait(2.0)
                continue
            if not batch_window_open(self.cfg) or self._pressure_blocks():
                self.stop_event.wait(1.0)
                continue
            try:
                result = run_one_pending_batch(self.cfg, should_yield=self._should_yield, normal_only=True)
                if result is not None:
                    if not result.get("yielded") and not result.get("cancelled"):
                        self.state.inc("batch_transcriptions")
                    continue
                cleanup = run_one_pending_batch_cleanup(self.cfg)
                if cleanup is not None:
                    if cleanup.get("cleanup_state") == "completed":
                        self.state.inc("batch_cleanups")
                    continue
                self.stop_event.wait(1.0)
            except Exception as exc:
                self.state.error(f"batch: {exc}")
                self.stop_event.wait(2.0)
