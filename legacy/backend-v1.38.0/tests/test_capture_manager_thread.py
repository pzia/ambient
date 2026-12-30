from __future__ import annotations

import threading
from typing import Any, cast

from ambient_transcriber.daemon import CaptureManager


def test_capture_manager_join_uses_thread_internal_stop() -> None:
    stop_event = threading.Event()
    stop_event.set()
    manager = CaptureManager(
        cast(Any, None),
        stop_event,
        cast(Any, None),
        cast(Any, None),
        cast(Any, lambda *args, **kwargs: None),
    )
    manager.start()
    manager.join(timeout=2)
    assert not manager.is_alive()


def test_capture_manager_does_not_override_thread_stop() -> None:
    assert "_stop" not in CaptureManager.__dict__
    assert "_stop_capture" in CaptureManager.__dict__
