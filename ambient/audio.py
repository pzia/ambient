import json
import shutil
import subprocess as sp
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from . import latency, metro, spool
from .config import SAMPLE_RATE, AudioConfig
from .core import create
from .live import Preview
from .store import db, root, settings
from .timeline import AudioReference
from .vad import EnergyVADSegmenter, SpeechSegment


def sources_detailed():
    """Noms de sources et code d'erreur d'énumération (#156).

    Distingue une énumération en échec (pactl absent, PipeWire injoignable)
    d'une énumération réussie sans aucune source.
    """
    from . import observability

    try:
        data = json.loads(
            sp.check_output(
                ["pactl", "-f", "json", "list", "sources"], timeout=3, stderr=sp.DEVNULL
            )
        )
        return [r["name"] for r in data if "ambient" not in r["name"].lower()], None
    except (OSError, ValueError, sp.SubprocessError) as exc:
        # Ne jamais journaliser str(exc) : il peut contenir un chemin privé.
        observability.log_event(
            "CAPTURE.SOURCES_ERROR",
            level="warning",
            component="audio",
            error_code="CAPTURE.PATCTL_ERROR",
            kind=type(exc).__name__,
        )
        return [], "CAPTURE.PATCTL_ERROR"


def sources():
    return sources_detailed()[0]


def room():
    return shutil.disk_usage(root()).free > 512 * 1024**2


def wanted_sources(c):
    """Sources voulues et cause de non-capture (#156).

    Retourne ``(wanted, cause)`` où ``cause`` distingue arrêt volontaire
    (``stopped``), espace insuffisant (``no_space``), échec d'énumération
    (``enum_error``) et absence de source (``no_source``) ; ``None`` quand des
    sources sont capturables.
    """
    if not c.record:
        return set(), "stopped"
    if not room():
        return set(), "no_space"
    names, enum_error = sources_detailed()
    wanted = set(c.sources) & set(names)
    if enum_error:
        return wanted, "enum_error"
    if not wanted:
        return wanted, "no_source"
    return wanted, None


def save(pcm, source, start, sid=None, aid=None, reference: AudioReference | None = None):
    if not room():
        raise OSError("STORAGE.FULL")
    return spool.save(pcm, source, start, sid, aid or uuid.uuid4().hex, reference)


MAX_INPUT = 150_000_000
FRAME_SAMPLES = SAMPLE_RATE * AudioConfig().frame_ms // 1000
FRAME_BYTES = FRAME_SAMPLES * 2
FRAME_DURATION_S = FRAME_SAMPLES / SAMPLE_RATE
FRAME_GAP_S = 0.1  # #96 : au-delà, des trames sont comptées comme perdues
HEAD_SILENCE_SAMPLES = SAMPLE_RATE * 280 // 1000
HEAD_SILENCE_FRAMES = HEAD_SILENCE_SAMPLES // FRAME_SAMPLES
CAPTURE_GAP_SECONDS = 5


class Oversized(ValueError):
    pass


def with_lead_in(segment: SpeechSegment) -> SpeechSegment:
    if not segment.lead_in_samples:
        segment.pcm = b"\x00" * (HEAD_SILENCE_SAMPLES * 2) + segment.pcm
        segment.lead_in_samples = HEAD_SILENCE_SAMPLES
    return segment


def segment_speech(
    pcm: bytes, clock_domain: str = "import-pcm-v2"
) -> list[SpeechSegment]:
    vad = EnergyVADSegmenter(AudioConfig())
    segments: list[SpeechSegment] = []
    for offset in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES):
        segments.extend(
            vad.feed(
                pcm[offset : offset + FRAME_BYTES],
                None,
                offset // 2,
                clock_domain,
            )
        )
    final = vad.flush()
    if final:
        segments.append(final)
    return [with_lead_in(segment) for segment in segments]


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
    for segment in segment_speech(p.stdout, f"import-pcm-v2:{sid}"):
        reference = AudioReference.from_segment(segment, "import", "source-relative")
        save(
            segment.pcm,
            "import",
            segment.start_sample / SAMPLE_RATE,
            sid,
            reference=reference,
        )
    return sid


def elapsed():
    # Linux CLOCK_BOOTTIME includes suspend but ignores wall clock steps.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class CaptureClock:
    def __init__(self):
        self.offset = time.time() - elapsed()

    def timestamp(self, tick):
        return self.offset + tick


@dataclass(slots=True)
class FrameTiming:
    timestamp: datetime
    start_sample: int
    clock_domain: str
    reset: bool


class CaptureTimeline:
    def __init__(self, clock: CaptureClock, track_id: str | None = None):
        self.clock = clock
        self.track_id = track_id or uuid.uuid4().hex
        self.epoch = 0
        self.sample_cursor = 0
        self.last_tick = elapsed()
        self.anchor_unix = clock.timestamp(self.last_tick)

    def frame(self, tick: float, sample_count: int) -> FrameTiming:
        reset = tick - self.last_tick > CAPTURE_GAP_SECONDS
        if reset:
            self.epoch += 1
            self.sample_cursor = 0
            self.anchor_unix = self.clock.timestamp(tick)
        start_sample = self.sample_cursor
        self.sample_cursor += sample_count
        self.last_tick = tick
        return FrameTiming(
            timestamp=datetime.fromtimestamp(
                self.anchor_unix + start_sample / SAMPLE_RATE, UTC
            ),
            start_sample=start_sample,
            clock_domain=(
                f"capture-boottime-v2:{self.track_id}:{self.epoch}"
            ),
            reset=reset,
        )


class Track:
    def __init__(self, name, clock):
        # #96 : compteurs de capture exposés par doctor (cumulatifs).
        self.frames_read = 0
        self.frames_lost = 0
        self.write_errors = 0
        self.restarts = 0
        self.clock = clock
        self.name = name
        self.timeline = CaptureTimeline(clock)
        self.last = self.timeline.last_tick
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
            stderr=sp.PIPE,  # #265 : métadonnées stderr, jamais le texte
        )
        # #265 : drain continu du stderr natif (sinon ffmpeg bloque sur un
        # pipe plein) ; seuls des compteurs sont journalisés en fin de piste.
        self.stderr_meter = metro.StderrMeter()
        stream = getattr(self.p, "stderr", None)
        self.stderr_drainer = (
            threading.Thread(target=self.stderr_meter.drain, args=(stream,), daemon=True)
            if stream is not None
            else None
        )
        if self.stderr_drainer is not None:
            self.stderr_drainer.start()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        # #96 : compteurs initialisés paresseusement — read() est aussi appelé
        # sur des Track construits sans __init__ (tests).
        if not hasattr(self, "frames_read"):
            self.frames_read = self.frames_lost = self.write_errors = 0
        vad = EnergyVADSegmenter(AudioConfig())

        preview: Preview | None = None
        sent = 0
        last_tick = self.timeline.last_tick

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
                seg = with_lead_in(seg)
                assert seg.started_at is not None
                reference = AudioReference.from_segment(
                    seg,
                    self.name,
                    "unix",
                    start_unix=seg.started_at.timestamp(),
                )
                latency.close_clip(aid)
                try:
                    save(
                        seg.pcm,
                        self.name,
                        seg.started_at.timestamp(),
                        aid=aid,
                        reference=reference,
                    )
                except Exception:
                    self.write_errors += 1  # #96 : erreurs d'écriture exposées
                    raise

        try:
            assert self.p.stdout
            while len(frame := self.p.stdout.read(FRAME_BYTES)) == FRAME_BYTES:
                tick = elapsed()
                gap = tick - last_tick
                last_tick = tick
                if gap > FRAME_GAP_S:
                    # #96 : trames perdues estimées depuis le trou de ticks.
                    self.frames_lost += max(0, round(gap / FRAME_DURATION_S) - 1)
                self.frames_read += 1
                timing = self.timeline.frame(tick, len(frame) // 2)
                if timing.reset:
                    emit(vad.flush())
                    vad = EnergyVADSegmenter(AudioConfig())
                self.last = tick
                for seg in vad.feed(
                    frame,
                    timing.timestamp,
                    timing.start_sample,
                    timing.clock_domain,
                ):
                    emit(seg)
                if not vad.active and preview:
                    emit(None)
                if len(vad.active) >= sent + 10 and vad.fresh_speech_frames >= 10:
                    if not preview:
                        first_timestamp = vad.active[0][1]
                        assert first_timestamp is not None
                        start = first_timestamp.timestamp()
                        preview = Preview(start, start - self.clock.offset)
                    while len(vad.active) >= sent + 10:
                        preview.feed(
                            b"".join(x[0] for x in vad.active[sent : sent + 10])
                        )
                        sent += 10
            emit(vad.flush())
        except Exception as exc:
            # Un thread Track qui meurt silencieusement passe pour un silence
            # réel (#96) : journaliser l'échec expurgé (jamais de traceback
            # brut, qui peut contenir des secrets) puis terminer calmement.
            # capture() détecte la piste figée et la redémarre.
            from . import observability

            observability.log_event(
                "CAPTURE.TRACK_ERROR",
                level="error",
                component="audio",
                error_code="CAPTURE.TRACK_ERROR",
                ids={"track": self.name},
                kind=type(exc).__name__,
            )
        finally:
            self.p.kill()
            # #265 : métadonnées du stderr natif en fin de piste (compteurs
            # seuls, jamais le texte). Gardes pour les Track de tests
            # construits sans __init__.
            drainer = getattr(self, "stderr_drainer", None)
            if drainer is not None:
                drainer.join(timeout=2)
            meter = getattr(self, "stderr_meter", None)
            if meter is not None:
                poll = getattr(self.p, "poll", None)
                meter.log("capture-ffmpeg", "audio", poll() if callable(poll) else None)


def retire_track(retired, name, t):
    """Cumule les compteurs d'une piste retirée sans écraser les totaux (#155).

    Une même source peut être retirée puis recréée plusieurs fois : les
    compteurs de chaque incarnation s'ajoutent aux totaux cumulés depuis le
    démarrage, sans double comptage (une piste est soit active, soit retired).
    """
    previous = retired.get(name)
    retired[name] = {
        key: getattr(t, key) + (previous[key] if previous else 0)
        for key in ("frames_read", "frames_lost", "write_errors", "restarts")
    }


def publish_capture_stats(tracks, retired, recording, wanted, cause=None):
    """#96/#156/#175 : publie les compteurs de capture dans runtime pour doctor/API.

    ``tracks`` sont les pistes actives, ``retired`` celles retirées (compteurs
    conservés et cumulés, #155). Les compteurs de premier niveau sont cumulatifs
    depuis le démarrage de la capture (toutes incarnations confondues) ; le
    dictionnaire ``tracks`` ne mesure que les connexions courantes. ``state``
    distingue capture active, dégradée, sans source ou arrêtée. ``cause``
    précise la raison de non-capture (#156) : arrêt volontaire, espace
    insuffisant, échec d'énumération, absence de source ; à défaut elle est
    déduite des compteurs (écriture, perte, redémarrage). ``wanted`` liste les
    sources voulues et chaque piste expose ``last`` (tick de sa dernière trame,
    domaine CLOCK_BOOTTIME) pour la fraîcheur par source (#175).
    """
    active = list(tracks.values())
    frames_read = sum(t.frames_read for t in active)
    frames_lost = sum(t.frames_lost for t in active)
    write_errors = sum(t.write_errors for t in active)
    restarts = sum(t.restarts for t in active)
    for r in retired.values():
        frames_read += r["frames_read"]
        frames_lost += r["frames_lost"]
        write_errors += r["write_errors"]
        restarts += r["restarts"]
    if cause is None and recording and wanted:
        if write_errors:
            cause = "write_error"
        elif frames_lost:
            cause = "frame_loss"
        elif restarts:
            cause = "restart"
    if not recording:
        state = "stopped"
    elif not wanted:
        state = "no_source"
    elif frames_lost or write_errors or restarts:
        state = "degraded"
    else:
        state = "ok"
    stats = {
        "state": state,
        "cause": cause,
        "frames_read": frames_read,
        "frames_lost": frames_lost,
        "track_restarts": restarts,
        "write_errors": write_errors,
        "wanted": sorted(wanted),
        "tracks": {
            name: {
                "frames_read": t.frames_read,
                "frames_lost": t.frames_lost,
                "write_errors": t.write_errors,
                "restarts": t.restarts,
                "last": getattr(t, "last", None),
            }
            for name, t in tracks.items()
        },
        "updated": time.time(),
    }
    with db(True) as d:
        d.execute(
            "insert or replace into runtime values('capture:stats',?)",
            (json.dumps(stats),),
        )


def capture():
    from . import workers

    clock = CaptureClock()
    tracks: dict[str, Track] = {}
    retired: dict[str, dict] = {}  # #96 : compteurs des pistes retirées
    seen: set[str] = set()
    try:
        while True:
            workers.heartbeat("capture")
            with db() as d:
                c = settings(d)
            wanted, cause = wanted_sources(c)
            for name, t in list(tracks.items()):
                if (
                    name not in wanted
                    or t.p.poll() is not None
                    or elapsed() - t.last > 5
                ):
                    t.p.kill()
                    t.thread.join(2)
                    retire_track(retired, name, t)
                    del tracks[name]
            for name in wanted - tracks.keys():
                t = Track(name, clock)
                if name in seen:
                    t.restarts = 1  # #96 : recréation après perte de la piste
                seen.add(name)
                tracks[name] = t
            publish_capture_stats(tracks, retired, c.record, wanted, cause)
            with db(True) as d:
                d.execute(
                    "insert or replace into runtime values('pcm',?)",
                    (json.dumps([t.last for t in tracks.values()]),),
                )
                d.execute(
                    "update sessions set active=null where active<=?",
                    (clock.timestamp(elapsed()) - 300,),
                )
                # #115 phase 1 : la fermeture après inactivité ferme aussi la
                # cible d'acquisition si sa session vient d'être inactive.
                from .core import close_target, current_target

                target = current_target(d)
                if target and not d.execute(
                    "select 1 from sessions where id=? and active is not null",
                    (target["sid"],),
                ).fetchone():
                    close_target(d, target["sid"])
            time.sleep(1)
    finally:
        for t in tracks.values():
            t.p.kill()
        for t in tracks.values():
            t.thread.join(3)
