"""Best-effort streaming preview. Durable jobs replay the final VAD clip independently."""

import json
import os
import queue
import select
import subprocess
import threading
import time
import uuid
from contextlib import ExitStack

from . import latency, observability, resources, tiny_context
from .core import create, reconcile
from .jobs import available
from .store import db, root, settings

PREVIEW_TIMEOUT = 12.0
slot = threading.BoundedSemaphore(1)


def conversation(d, start, reference=None):
    if reference is not None:
        from .reconciliation import find_conversation

        sid, handled = find_conversation(d, reference)
        if handled:
            if sid is None:
                sid = create(d, active=start)
            # #115 phase 1 : la conversation rattachée devient la cible ouverte
            # (unicité transactionnelle dans la même transaction).
            from .core import open_target

            open_target(d, sid)
            return sid
    r = d.execute(
        "select id from sessions where active>? and active<? order by active desc limit 1",
        (start - 300, start + 300),
    ).fetchone()
    sid = r[0] if r else create(d, active=start)
    # #115 phase 1 : toute acquisition rattache à une cible ouverte unique.
    from .core import open_target

    open_target(d, sid)
    return sid


def update_words(committed, events):
    if not any(e["type"] in ("partial", "commit") for e in events):
        return ""
    pending: list[str] = []
    for event in events:
        if event["type"] == "commit":
            committed.extend(w["text"] for w in event["words"])
            pending = []
        elif event["type"] == "partial":
            # Tiny v10 tail is the low-latency continuation of the open words.
            # Both arrays are replaced by the next partial, never accumulated.
            pending = [w["text"] for w in (*event["open"], *event.get("tail", ()))]
    return " ".join(committed + pending).strip()


def exchange(p, frame: bytes, closed: threading.Event) -> list | None:
    """One bounded pipe round trip. A healthy session can outlive the deadline."""
    end = time.monotonic() + PREVIEW_TIMEOUT
    poll = select.poll()

    def ready():
        while not closed.is_set():
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError
            if poll.poll(min(100, max(1, int(left * 1000)))):
                return not closed.is_set()
        return False

    src, dst = p.stdin.fileno(), p.stdout.fileno()
    os.set_blocking(src, False)
    poll.register(src, select.POLLOUT)
    data = memoryview(frame)
    while data:
        if not ready():
            return None
        data = data[os.write(src, data):]
    poll.unregister(src)
    poll.register(dst, select.POLLIN)
    line = bytearray()
    while ready():
        block = os.read(dst, 65536)
        if not block:
            raise BrokenPipeError
        line.extend(block)
        if len(line) > 1024 * 1024:
            raise ValueError
        if b"\n" in block:
            events = json.loads(line)
            if not isinstance(events, list):
                raise ValueError
            return events
    return None


class Preview:
    def __init__(self, start, first_tick=None):
        self.first_tick = first_tick
        self.id = uuid.uuid4().hex
        self.frames: queue.Queue[bytes] = queue.Queue(64)
        self.closed = threading.Event()
        self.start = start
        self.started = False
        self._lock = threading.Lock()
        self.history: list[bytes] = []
        self.restarted = False
        self.sid: int | None = None
        self.previous = ""
        self.try_start()

    def try_start(self):
        # #137 : le lock sérialise try_start avec le finally de process()
        # pour qu'une reprise ne voie jamais started=False avec le slot encore
        # détenu (course qui empêchait le redémarrage).
        with self._lock:
            if not self.started and slot.acquire(False):
                self.started = True
                threading.Thread(target=self.process, daemon=True).start()

    def close(self):
        self.closed.set()
        try:
            self.frames.put_nowait(b"")
        except queue.Full:
            pass

    def feed(self, data):
        if self.closed.is_set():
            return
        self.try_start()
        try:
            self.frames.put_nowait(data)
        except queue.Full:
            self.closed.set()

    def process(self):
        try:
            while not self.closed.is_set():
                try:
                    self._stream()
                    return
                except TimeoutError:
                    observability.log_event(
                        "PREVIEW.TIMEOUT",
                        level="warning",
                        component="preview",
                        error_code="PREVIEW.TIMEOUT",
                        ids={"preview": self.id},
                    )
                    if self.restarted:
                        self.closed.set()
                        return
                    self.restarted = True
        except queue.Empty:
            # Aucune frame en 2 s : inactivité, la reprise est possible au
            # prochain feed (#137 : started est réarmé dans le finally).
            observability.log_event(
                "PREVIEW.STOPPED",
                component="preview",
                ids={"preview": self.id},
                reason="queue_empty",
            )
            return
        except json.JSONDecodeError:
            self.closed.set()
            observability.log_event(
                "PREVIEW.ERROR",
                level="warning",
                component="preview",
                error_code="TINY.INVALID_JSON",
                ids={"preview": self.id},
            )
            return
        except OSError:
            self.closed.set()
            # Ne jamais journaliser str(exc) : chemin privé possible (#137).
            observability.log_event(
                "PREVIEW.ERROR",
                level="warning",
                component="preview",
                error_code="PREVIEW.OS_ERROR",
                ids={"preview": self.id},
            )
            return
        except (ValueError, KeyError, TypeError):
            self.closed.set()
            observability.log_event(
                "PREVIEW.ERROR",
                level="warning",
                component="preview",
                error_code="PREVIEW.INFER_ERROR",
                ids={"preview": self.id},
            )
            return
        finally:
            # #137 : réarmer started permet une reprise au prochain feed ;
            # sans cela le preview restait muet après sa première terminaison.
            with self._lock:
                self.started = False
                slot.release()

    def _stream(self):
        with db() as d:
            c = settings(d)
            context = tiny_context.terms(d) if c.tiny_glossary else []
        if not c.live or "tiny" not in c.profiles or not available("tiny", True):
            return
        m = root() / "models"
        reservation = resources.acquire("tiny", resources.PREVIEW_AS_BYTES)
        if reservation is None:
            return
        stack = ExitStack()
        stack.callback(resources.release, reservation)
        cmd = [
            "prlimit",
            f"--as={resources.PREVIEW_AS_BYTES}",
            "--cpu=30",
            "--",
            "nice",
            m / "tiny",
            m / "fr-de.tzf",
            m / "silero_vad.onnx",
            "1",
        ]
        with (
            stack,
            tiny_context.options(context) as options,
            subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **options,
            ) as p,
        ):
            resources.attach(reservation, p)
            assert p.stdin and p.stdout
            observability.log_event(
                "PREVIEW.STARTED",
                component="preview",
                ids={"preview": self.id},
            )

            committed: list[str] = []
            index = 0
            try:
                while not self.closed.is_set():
                    with db() as d:
                        current = settings(d)
                    if not current.live or "tiny" not in current.profiles:
                        self.closed.set()
                        break
                    # Replay from the same origin after a restart. Suppress
                    # intermediate revisions until we have caught up.
                    if index == len(self.history):
                        frame = self.frames.get(timeout=2)
                        if not frame:
                            break
                        self.history.append(frame)
                    events = exchange(p, self.history[index], self.closed)
                    if events is None:
                        break
                    index += 1
                    text = update_words(committed, events)
                    if index < len(self.history) or not text or text == self.previous:
                        continue
                    with db(True) as d:
                        current = settings(d)
                        if self.closed.is_set() or not current.live or "tiny" not in current.profiles:
                            break
                        if self.sid is None:
                            self.sid = conversation(d, self.start)
                        reconcile(d, self.sid, self.id, "partial", text, self.start)
                        if self.first_tick is not None:
                            latency.observe(d, "first_partial", self.first_tick)
                            self.first_tick = None
                    self.previous = text
                observability.log_event(
                    "PREVIEW.STOPPED", component="preview",
                    ids={"preview": self.id}, reason="closed",
                )
            finally:
                p.kill()
