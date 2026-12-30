from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import AppConfig
from .daemon_state import DaemonState
from .storage import (
    add_session_event, attach_stream_to_session, close_session, continue_session_transition,
    create_session, get_session, list_session_audio_archives, prune_ghost_sessions,
)
from .streams import CaptureTarget

class SessionCoordinator:
    """Corrèle les streams à une continuité conversationnelle.

    La V1.1 conserve volontairement une seule session live courante sur un poste
    personnel. En revanche, elle enregistre pourquoi chaque nouveau stream lui est
    rattaché (même device, direction complémentaire, application, continuité).
    Ce modèle permet de faire évoluer ultérieurement le score vers plusieurs
    conversations concurrentes sans modifier le stockage.
    """

    def __init__(self, cfg: AppConfig, state: DaemonState) -> None:
        self.cfg = cfg
        self.state = state
        self.lock = threading.Lock()
        self.session_id: int | None = None
        self.last_speech_monotonic: float | None = None
        # Horloge murale persistante en mémoire : contrairement à monotonic(), elle
        # permet de constater un long trou après suspension/hibernation du poste.
        self.last_speech_at: datetime | None = None
        self.stream_ids: set[int] = set()
        self.device_directions: dict[str, set[str]] = {}
        self.applications: set[str] = set()

    def _new_session(self, started_at: datetime) -> int:
        session_id = create_session(
            self.cfg.storage.database_path,
            origin="live_capture",
            started_at=started_at.isoformat(timespec="milliseconds"),
            title=None,
            metadata={"created_by": "continuous-daemon", "correlation": "stream-aware-v1"},
        )
        self.session_id = session_id
        self.stream_ids.clear()
        self.device_directions.clear()
        self.applications.clear()
        self.state.set("current_session_id", session_id)
        return session_id

    def _close_current_for_idle(self, *, closed_at: datetime, gap_seconds: float) -> None:
        if self.session_id is None:
            return
        add_session_event(
            self.cfg.storage.database_path,
            session_id=self.session_id,
            stream_id=None,
            event_type="session_idle_closed",
            occurred_at=closed_at.isoformat(timespec="milliseconds"),
            detail={
                "gap_seconds": round(max(0.0, float(gap_seconds)), 3),
                "threshold_seconds": int(self.cfg.daemon.session_idle_close_seconds),
                "reason": "real-capture-gap",
            },
        )
        close_session(self.cfg.storage.database_path, self.session_id)
        prune_ghost_sessions(self.cfg.storage.database_path)
        self.session_id = None
        self.last_speech_monotonic = None
        self.last_speech_at = None
        self.stream_ids.clear()
        self.device_directions.clear()
        self.applications.clear()
        self.state.set("current_session_id", None)

    def touch(self, target: CaptureTarget, stream_id: int, started_at: datetime) -> int:
        with self.lock:
            now_mono = time.monotonic()
            if self.session_id is not None and self.last_speech_at is not None:
                real_gap = max(0.0, (started_at - self.last_speech_at).total_seconds())
                if real_gap >= float(self.cfg.daemon.session_idle_close_seconds):
                    self._close_current_for_idle(closed_at=started_at, gap_seconds=real_gap)
            if self.session_id is None:
                session_id = self._new_session(started_at)
                score = 100.0
                reasons = ["new-session"]
            else:
                session_id = self.session_id
                score = 0.0
                reasons: list[str] = []
                if self.last_speech_monotonic is not None:
                    gap = now_mono - self.last_speech_monotonic
                    if gap <= self.cfg.daemon.session_correlation_window_seconds:
                        score += 30.0
                        reasons.append("temporal-continuity")
                    elif gap <= self.cfg.daemon.session_idle_close_seconds:
                        score += 10.0
                        reasons.append("same-open-session")
                directions = self.device_directions.get(target.device_key, set())
                if directions:
                    score += 40.0
                    reasons.append("same-physical-device")
                    if target.direction not in directions:
                        score += 20.0
                        reasons.append("paired-input-output")
                if self.applications.intersection(target.applications):
                    score += 25.0
                    reasons.append("shared-application")
                if target.default:
                    score += 5.0
                    reasons.append("default-endpoint")
                if not reasons:
                    reasons.append("live-session-fallback")

            if stream_id not in self.stream_ids:
                attach_stream_to_session(
                    self.cfg.storage.database_path,
                    session_id=session_id,
                    stream_id=stream_id,
                    correlation_score=score,
                    reasons=reasons,
                )
                add_session_event(
                    self.cfg.storage.database_path,
                    session_id=session_id,
                    stream_id=stream_id,
                    event_type="stream_attached",
                    occurred_at=started_at.isoformat(timespec="milliseconds"),
                    detail={
                        "target": target.key,
                        "device_key": target.device_key,
                        "direction": target.direction,
                        "score": score,
                        "reasons": reasons,
                    },
                )
                self.stream_ids.add(stream_id)
            self.device_directions.setdefault(target.device_key, set()).add(target.direction)
            self.applications.update(target.applications)
            self.last_speech_monotonic = now_mono
            self.last_speech_at = started_at
            return session_id

    def explicit_create(self, *, title: str | None, replace_active: bool, started_at: datetime) -> dict[str, Any]:
        with self.lock:
            replaced = self.session_id
            if replaced is not None and not replace_active:
                raise ValueError("active_session_conflict")
            if replaced is not None:
                close_session(self.cfg.storage.database_path, replaced)
            session_id = create_session(
                self.cfg.storage.database_path, origin="live_capture",
                started_at=started_at.isoformat(timespec="milliseconds"), title=title,
                metadata={"created_by":"explicit-api","correlation":"stream-aware-v1"},
            )
            self.session_id = session_id
            self.last_speech_monotonic = None
            self.last_speech_at = None
            self.stream_ids.clear(); self.device_directions.clear(); self.applications.clear()
            self.state.set("current_session_id", session_id)
            return {"id":session_id,"origin":"live_capture","status":"open","title":title,
                    "started_at":started_at.isoformat(timespec="milliseconds"),"replaced_session_id":replaced}

    def explicit_continue(self, *, session_id: int, replace_active: bool, continued_at: datetime) -> dict[str, Any]:
        with self.lock:
            target = get_session(self.cfg.storage.database_path, session_id)
            if not target:
                raise KeyError("session")
            if str(target.get("status") or "") != "closed":
                raise ValueError("session_not_closed")
            if str(target.get("origin") or "") != "live_capture":
                raise ValueError("session_origin_not_continuable")
            archives = list_session_audio_archives(self.cfg.storage.database_path, session_id)
            if not any(Path(str(a.get("audio_path") or "")).is_file() and str(a.get("state") or "") != "deleted" for a in archives):
                raise ValueError("session_audio_unavailable")

            replaced = self.session_id
            if replaced is not None and not replace_active:
                raise ValueError("active_session_conflict")
            result = continue_session_transition(
                self.cfg.storage.database_path,
                session_id=session_id,
                replaced_session_id=replaced if replace_active else None,
                continued_at=continued_at.isoformat(timespec="milliseconds"),
            )
            self.session_id = session_id
            self.last_speech_monotonic = None
            self.last_speech_at = None
            self.stream_ids.clear()
            self.device_directions.clear()
            self.applications.clear()
            self.state.set("current_session_id", session_id)
            return result

    def stream_closed(self, target: CaptureTarget, stream_id: int) -> None:
        with self.lock:
            if self.session_id is not None and stream_id in self.stream_ids:
                add_session_event(
                    self.cfg.storage.database_path,
                    session_id=self.session_id,
                    stream_id=stream_id,
                    event_type="stream_closed",
                    detail={"target": target.key, "device_key": target.device_key, "direction": target.direction},
                )

    def gap(self, session_id: int, *, stream_id: int | None, reason: str, detail: dict[str, Any]) -> None:
        add_session_event(
            self.cfg.storage.database_path,
            session_id=session_id,
            stream_id=stream_id,
            event_type="audio_gap",
            detail={"reason": reason, **detail},
        )

    def maybe_close_idle(self) -> None:
        with self.lock:
            if self.session_id is None or self.last_speech_at is None:
                return
            now = datetime.now().astimezone()
            gap = max(0.0, (now - self.last_speech_at).total_seconds())
            if gap >= float(self.cfg.daemon.session_idle_close_seconds):
                self._close_current_for_idle(closed_at=now, gap_seconds=gap)

    def close(self) -> None:
        with self.lock:
            if self.session_id is not None:
                close_session(self.cfg.storage.database_path, self.session_id)
                prune_ghost_sessions(self.cfg.storage.database_path)
                self.session_id = None
                self.last_speech_monotonic = None
                self.last_speech_at = None
                self.state.set("current_session_id", None)
