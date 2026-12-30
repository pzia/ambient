import json
import shutil
import subprocess as sp
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime

from . import latency, spool
from .config import AudioConfig
from .core import create
from .live import Preview
from .store import db, root, settings
from .vad import EnergyVADSegmenter, frame_rms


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
    return spool.save(pcm, source, start, sid, aid or uuid.uuid4().hex)


MAX_INPUT = 150_000_000

FRAME_SAMPLES = 640  # 40 ms à 16 kHz
MIN_SILENCE_FRAMES = 8  # 0,32 s : coupure des segments aux pauses (contournement tinyasr #107)
PRE_ROLL_FRAMES = 3  # conserve un court silence avant la parole, sans garder un long leading silence
HEAD_SILENCE_FRAMES = 7  # ~0,28 s de silence en tête visé pour les segments coupés
SPEECH_RMS = 180.0  # vad_min_rms par défaut


class Oversized(ValueError):
    pass


def segment_speech(pcm: bytes) -> list[tuple[float, bytes]]:
    """Segmente le PCM importé aux silences ≥ 0,32 s.

    Retourne des couples (début en secondes dans le PCM original, PCM du
    segment). La coupe au milieu d'une pause garantit que chaque segment
    commence et se termine dans le silence, jamais en plein milieu d'un mot —
    ce qui évite les transcriptions vides de tinyasr #107. Le début de chaque
    segment est réduit à un court pré-roll avant la première trame voiced :
    un long silence ou bruit initial fait que Tiny n'écrit rien pour la
    phrase suivante. Si le segment commence par un silence court (< ~0,3 s),
    il est complété à ~0,3 s de silence en tête ; un segment qui commence
    directement par la parole n'est pas modifié. Les segments sans parole
    sont ignorés.
    """
    size = FRAME_SAMPLES * 2
    frames = [pcm[i : i + size] for i in range(0, len(pcm) - size + 1, size)]
    voiced = [frame_rms(f) >= SPEECH_RMS for f in frames]
    cuts = []
    i = 0
    while i < len(frames):
        if voiced[i]:
            i += 1
            continue
        j = i
        while j < len(frames) and not voiced[j]:
            j += 1
        if j - i >= MIN_SILENCE_FRAMES:
            cuts.append(i + (j - i) // 2)  # coupe au milieu de la pause
        i = j
    bounds = [0, *cuts, len(frames)]
    segments = []
    for a, b in zip(bounds, bounds[1:], strict=False):
        first = next((k for k in range(a, b) if voiced[k]), None)
        if first is None:
            continue
        start = max(a, first - PRE_ROLL_FRAMES)
        seg = b"".join(frames[start:b])
        lead = first - start  # trames de silence en tête du segment
        if 0 < lead < HEAD_SILENCE_FRAMES:
            # Silence en tête court : on le complète à ~0,3 s (contournement
            # tinyasr #107). Un segment qui commence par la parole (lead = 0)
            # n'est pas modifié.
            pad = (HEAD_SILENCE_FRAMES - lead) * size
            seg = b"\x00" * pad + seg
        segments.append((start * FRAME_SAMPLES / 16000, seg))
    return segments


def decode(file):
    with tempfile.TemporaryFile() as bounded:
        total = 0
        while chunk := file.read(min(1024 * 1024, MAX_INPUT - total + 1)):
            total += len(chunk)
            if total > MAX_INPUT:
                raise Oversized
            bounded.write(chunk)
        bounded.seek(0)
        return decode_bounded(bounded)


def decode_bounded(file):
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
    for start, seg in segment_speech(p.stdout):
        save(seg, "import", start, sid)
    return sid


def elapsed():
    # Linux CLOCK_BOOTTIME includes suspend but ignores wall clock steps.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class CaptureClock:
    def __init__(self):
        self.offset = time.time() - elapsed()

    def timestamp(self, tick):
        return self.offset + tick


class Track:
    def __init__(self, name, clock):
        self.clock = clock
        self.name = name
        self.last = elapsed()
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
                preview.close()
                aid = preview.id
                preview = None
            sent = 0
            if seg:
                if aid is None:
                    aid = uuid.uuid4().hex
                latency.close_clip(aid)
                save(seg.pcm, self.name, seg.started_at.timestamp(), aid=aid)

        try:
            assert self.p.stdout
            while len(frame := self.p.stdout.read(640)) == 640:
                tick = elapsed()
                now = datetime.fromtimestamp(self.clock.timestamp(tick), UTC)
                if tick - self.last > 5:
                    emit(vad.flush())
                    vad = EnergyVADSegmenter(AudioConfig())
                self.last = tick
                for seg in vad.feed(frame, now):
                    emit(seg)
                if not vad.active and preview:
                    emit(None)
                if len(vad.active) >= sent + 10 and vad.fresh_speech_frames >= 10:
                    if not preview:
                        start = vad.active[0][1].timestamp()
                        preview = Preview(start, start - self.clock.offset)
                    while len(vad.active) >= sent + 10:
                        preview.feed(
                            b"".join(x[0] for x in vad.active[sent : sent + 10])
                        )
                        sent += 10
            emit(vad.flush())
        finally:
            self.p.kill()


def capture():
    clock = CaptureClock()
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
                    or elapsed() - t.last > 5
                ):
                    t.p.kill()
                    t.thread.join(2)
                    del tracks[name]
            for name in wanted - tracks.keys():
                tracks[name] = Track(name, clock)
            with db(True) as d:
                d.execute(
                    "insert or replace into runtime values('pcm',?)",
                    (json.dumps([t.last for t in tracks.values()]),),
                )
                d.execute(
                    "update sessions set active=null where active<=?",
                    (clock.timestamp(elapsed()) - 300,),
                )
            time.sleep(1)
    finally:
        for t in tracks.values():
            t.p.kill()
        for t in tracks.values():
            t.thread.join(3)
