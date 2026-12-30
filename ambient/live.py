"""Best-effort streaming preview. Durable jobs replay the final VAD clip independently."""

import json
import queue
import subprocess
import threading
import uuid

from .core import create, reconcile
from .jobs import available
from .store import db, root, settings

PREVIEW_TIMEOUT = 12.0
slot = threading.BoundedSemaphore(1)


def conversation(d, start):
    r = d.execute(
        "select id from sessions where active>? and active<? order by active desc limit 1",
        (start - 300, start + 300),
    ).fetchone()
    return r[0] if r else create(d, active=start)


class Preview:
    def __init__(self, start):
        self.id = uuid.uuid4().hex
        self.frames: queue.Queue[bytes] = queue.Queue(64)
        self.closed = threading.Event()
        self.start = start
        if slot.acquire(False):
            threading.Thread(target=self.process, daemon=True).start()

    def feed(self, data):
        try:
            self.frames.put_nowait(data)
        except queue.Full:
            self.closed.set()

    def process(self):
        try:
            with db() as d:
                c = settings(d)
            if not c.live or "tiny" not in c.profiles or not available("tiny", True):
                return
            m = root() / "models"
            cmd = [
                "prlimit",
                "--as=1073741824",
                "--cpu=30",
                "--",
                "nice",
                m / "tiny",
                m / "fr-de.tzf",
                m / "silero_vad.onnx",
                "1",
            ]
            with subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as p:
                assert p.stdin and p.stdout

                def expire():
                    self.closed.set()
                    p.kill()

                deadline = threading.Timer(PREVIEW_TIMEOUT, expire)
                deadline.start()
                try:
                    while not self.closed.is_set():
                        frame = self.frames.get(timeout=2)
                        p.stdin.write(frame)
                        p.stdin.flush()
                        events = json.loads(p.stdout.readline())
                        for e in events:
                            if e["type"] != "partial" or not e["open"]:
                                continue
                            text = " ".join(w["text"] for w in e["open"])
                            with db(True) as d:
                                if self.closed.is_set() or not settings(d).live:
                                    return
                                sid = conversation(d, self.start)
                                reconcile(d, sid, self.id, "partial", text)
                            return
                finally:
                    deadline.cancel()
                    p.kill()
        except (OSError, ValueError, queue.Empty):
            return
        finally:
            slot.release()
