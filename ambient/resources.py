import subprocess as sp
import threading
from dataclasses import dataclass

import psutil

JOB_AS_BYTES = 8 * 1024**3
PREVIEW_AS_BYTES = 1024**3
TINY_JOB_AS_BYTES = PREVIEW_AS_BYTES
PERSISTENT_AS_BYTES = JOB_AS_BYTES


class ResourceBusy(RuntimeError):
    pass


@dataclass
class Reservation:
    profile: str
    reserved_bytes: int
    process: sp.Popen | None = None


_lock = threading.RLock()
_reservations: list[Reservation] = []
_preempt_requested = False


def reservation_bytes(profile: str) -> int:
    return TINY_JOB_AS_BYTES if profile == "tiny" else JOB_AS_BYTES


def budget_for_total(total: int) -> int:
    return min(total, max(total * 3 // 4, PREVIEW_AS_BYTES))


def budget_bytes() -> int:
    return budget_for_total(psutil.virtual_memory().total)


def _prune_locked() -> None:
    global _reservations, _preempt_requested
    _reservations = [
        reservation
        for reservation in _reservations
        if reservation.process is None or reservation.process.poll() is None
    ]
    if not _reservations:
        _preempt_requested = False


def _fits_locked(profile: str, reserved_bytes: int) -> bool:
    used = sum(item.reserved_bytes for item in _reservations)
    fits = used + reserved_bytes <= budget_bytes()
    return fits and (profile == "tiny" or not _preempt_requested)


def can_acquire(profile: str, reserved_bytes: int) -> bool:
    if reserved_bytes <= 0:
        raise ValueError("Invalid resource reservation")
    with _lock:
        _prune_locked()
        return _fits_locked(profile, reserved_bytes)


def request_preemption() -> None:
    global _preempt_requested
    with _lock:
        _preempt_requested = True


def acquire(profile: str, reserved_bytes: int) -> Reservation | None:
    global _preempt_requested
    if reserved_bytes <= 0:
        raise ValueError("Invalid resource reservation")
    with _lock:
        _prune_locked()
        fits = _fits_locked(profile, reserved_bytes)
        if profile == "tiny":
            _preempt_requested = not fits
        if not fits:
            return None
        reservation = Reservation(profile, reserved_bytes)
        _reservations.append(reservation)
        return reservation


def attach(reservation: Reservation, process: sp.Popen) -> None:
    with _lock:
        reservation.process = process


def release(reservation: Reservation | None) -> None:
    global _reservations, _preempt_requested
    if reservation is None:
        return
    with _lock:
        _reservations = [item for item in _reservations if item is not reservation]
        if not _reservations:
            _preempt_requested = False


def should_preempt() -> bool:
    with _lock:
        _prune_locked()
        used = sum(item.reserved_bytes for item in _reservations)
        return _preempt_requested or used > budget_bytes()


def snapshot() -> dict:
    with _lock:
        _prune_locked()
        reserved = sum(item.reserved_bytes for item in _reservations)
        rss = 0
        for reservation in _reservations:
            if reservation.process is None:
                continue
            try:
                rss += psutil.Process(reservation.process.pid).memory_info().rss
            except (OSError, psutil.Error):
                pass
        return {
            "reserved_bytes": reserved,
            "rss_bytes": rss,
            "budget_bytes": budget_bytes(),
            "processes": len(_reservations),
            "preempt_requested": _preempt_requested,
            "over_budget": reserved > budget_bytes(),
        }


def _reset() -> None:
    global _reservations, _preempt_requested
    with _lock:
        _reservations = []
        _preempt_requested = False
