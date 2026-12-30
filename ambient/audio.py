import hashlib
import json
import os
import shutil
import subprocess as sp
import threading
import time
import uuid
import wave
from datetime import UTC, datetime

from .config import AudioConfig
from .core import create
from .live import Preview, conversation
from .store import db, root, settings
from .vad import EnergyVADSegmenter


def sources():
    try:
        data = json.loads(
            sp.check_output(
                ["pactl", "-f", "json", "list", "sources"], timeout=3, stderr=sp.DEVNULL
            )
        )
        return [r["name"] for r in data if "ambient" not in r["name"].lower()]
    except (OSError, ValueError, sp.SubprocessError):
        return []


def room():
    return shutil.disk_usage(root()).free > 512 * 1024**2


def save(pcm, source, start, sid=None, aid=None):
    if not room():
        raise OSError("STORAGE.FULL")
    aid = aid or uuid.uuid4().hex
    path = root() / "hot" / aid
    with path.open("xb") as f:
        with wave.open(f, "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(pcm)
        f.flush()
        os.fsync(f.fileno())
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    ms = len(pcm) // 32
    with db(True) as d:
        if sid is None:
            sid = conversation(d, start)
            d.execute(
                "update sessions set active=max(active,?) where id=?",
                (start + ms / 1000, sid),
            )
        duplicate = d.execute(
            "select 1 from assets where sid=? and sha=? and abs(start-?)<1",
            (sid, sha, start),
        ).fetchone()
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            (aid, sid, source, start, ms, sha),
        )
        if (
            not duplicate
            or d.execute("select 1 from ops where oid=?", ("audio:" + aid,)).fetchone()
        ):
            for profile in settings(d).profiles:
                d.execute(
                    "insert or ignore into jobs(asset,profile) values(?,?)",
                    (aid, profile),
                )
    return sid


def decode(file):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-protocol_whitelist",
        "pipe",
        "-i",
        "pipe:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "-t",
        "1800",
        "pipe:1",
    ]
    p = sp.run(
        cmd, stdin=file, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=90, check=True
    )
    if not p.stdout or len(p.stdout) >= 57600000:
        raise ValueError
    sid = None
    with db(True) as d:
        sid = create(d, "Import")
    for i in range(0, len(p.stdout), 320000):
        save(p.stdout[i : i + 320000], "import", i / 32000, sid)
    return sid


class Track:
    def __init__(self, name):
        self.name = name
        self.last = time.time()
        self.p = sp.Popen(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "pulse",
                "-i",
                name,
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
        )
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        vad = EnergyVADSegmenter(AudioConfig())

        preview: Preview | None = None
        sent = 0

        def emit(seg):
            nonlocal preview, sent
            aid = None
            if preview:
                preview.closed.set()
                aid = preview.id
                preview = None
            sent = 0
            if seg:
                save(seg.pcm, self.name, seg.started_at.timestamp(), aid=aid)

        try:
            assert self.p.stdout
            while len(frame := self.p.stdout.read(640)) == 640:
                now = datetime.now(UTC)
                if now.timestamp() - self.last > 5:
                    emit(vad.flush())
                    vad = EnergyVADSegmenter(AudioConfig())
                self.last = now.timestamp()
                for seg in vad.feed(frame, now):
                    emit(seg)
                if not vad.active and preview:
                    emit(None)
                if len(vad.active) >= sent + 10 and vad.fresh_speech_frames >= 10:
                    if not preview:
                        preview = Preview(vad.active[0][1].timestamp())
                    while len(vad.active) >= sent + 10:
                        preview.feed(
                            b"".join(x[0] for x in vad.active[sent : sent + 10])
                        )
                        sent += 10
            emit(vad.flush())
        finally:
            self.p.kill()


def capture():
    tracks: dict[str, Track] = {}
    try:
        while True:
            with db() as d:
                c = settings(d)
            wanted = set(c.sources) & set(sources()) if c.record and room() else set()
            for name, t in list(tracks.items()):
                if (
                    name not in wanted
                    or t.p.poll() is not None
                    or time.time() - t.last > 5
                ):
                    t.p.kill()
                    t.thread.join(2)
                    del tracks[name]
            for name in wanted - tracks.keys():
                tracks[name] = Track(name)
            with db(True) as d:
                d.execute(
                    "insert or replace into runtime values('pcm',?)",
                    (json.dumps([t.last for t in tracks.values()]),),
                )
                d.execute(
                    "update sessions set active=null where active<=?",
                    (time.time() - 300,),
                )
            time.sleep(1)
    finally:
        for t in tracks.values():
            t.p.kill()
        for t in tracks.values():
            t.thread.join(3)
