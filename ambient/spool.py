"""Recoverable handoff from capture/import to the SQLite job queue."""

import fcntl
import hashlib
import io
import os
import re
import sqlite3
import time
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import observability
from .config import SAMPLE_RATE, STTProfile
from .live import conversation
from .reconciliation import register_audio_reference
from .store import db, root, settings
from .timeline import AudioReference, legacy_reference, persist_reference


class Clip(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    version: Literal[1, 2] = 1
    aid: str = Field(pattern="^[0-9a-f]{32}$")
    sid: int | None
    source: str
    start: float
    ms: int = Field(ge=0)
    sha: str = Field(pattern="^[0-9a-f]{64}$")
    profiles: list[STTProfile]
    timeline: AudioReference | None = None

    @model_validator(mode="after")
    def validate_timeline(self):
        if (self.version == 2) != (self.timeline is not None):
            raise ValueError("Timeline version mismatch")
        if self.timeline:
            start_sample = self.timeline.start_sample
            if start_sample is None:
                raise ValueError("Sample range required")
            expected_start = (
                self.timeline.start_unix
                if self.timeline.time_base == "unix"
                else start_sample / SAMPLE_RATE
            )
            if expected_start is None or abs(self.start - expected_start) > 0.000001:
                raise ValueError("Timeline start mismatch")
            if self.ms != self.timeline.pcm_samples * 1000 // SAMPLE_RATE:
                raise ValueError("Timeline duration mismatch")
            if self.source != self.timeline.source:
                raise ValueError("Timeline source mismatch")
        return self


@contextmanager
def directory(path: Path, lock: bool = False):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if lock:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def write(path: Path, data: bytes):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def save(pcm, source, start, sid, aid, reference: AudioReference | None = None):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        w.writeframes(pcm)
    data = buf.getvalue()
    with db() as d:
        profiles = settings(d).profiles
    clip = Clip(
        version=2 if reference else 1,
        aid=aid,
        sid=sid,
        source=source,
        start=start,
        ms=len(pcm) // 32,
        sha=hashlib.sha256(data).hexdigest(),
        profiles=profiles,
        timeline=reference,
    )
    folder = root() / "hot" / ("pending-" + clip.aid)
    folder.mkdir(mode=0o700)
    with directory(folder, True) as fd, directory(folder.parent) as parent:
        os.fsync(parent)
        write(folder / "clip.json", clip.model_dump_json().encode())
        os.fsync(fd)
        write(folder / "audio.wav", data)
        os.fsync(fd)
        return publish(folder, clip, parent)


def register(clip: Clip):
    reference = clip.timeline or legacy_reference(clip.source, clip.start, clip.ms)
    duration = clip.ms / 1000
    if (
        reference.start_sample is not None
        and reference.end_sample is not None
        and reference.segmentation_version >= 2
    ):
        duration = (reference.end_sample - reference.start_sample) / reference.sample_rate
    with db(True) as d:
        existing = d.execute(
            "select sid,sha from assets where id=?", (clip.aid,)
        ).fetchone()
        if existing:
            if existing["sha"] != clip.sha:
                raise ValueError("SPOOL.CONFLICT")
            persist_reference(d, clip.aid, reference)
            return existing["sid"]
        sid = clip.sid
        preview = d.execute(
            "select sid from ops where oid=?", ("audio:" + clip.aid,)
        ).fetchone()
        if sid is None:
            sid = preview[0] if preview else conversation(d, clip.start, reference)
            d.execute(
                "update sessions set active=max(coalesce(active,?),?) where id=?",
                (clip.start, clip.start + duration, sid),
            )
        register_audio_reference(d, sid, clip.aid, reference)
        duplicate = d.execute(
            "select 1 from assets where sid=? and sha=? and abs(start-?)<1",
            (sid, clip.sha, clip.start),
        ).fetchone()
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            (clip.aid, sid, clip.source, clip.start, clip.ms, clip.sha),
        )
        observability.log_event(
            "ASSET.REGISTERED",
            component="spool",
            ids={"sid": sid, "asset": clip.aid},
            start=clip.start,
            preview=preview is not None,
        )
        persist_reference(d, clip.aid, reference)
        if duplicate and not preview:
            d.execute("update assets set done=? where id=?", (time.time(), clip.aid))
        else:
            d.executemany(
                "insert or ignore into jobs(asset,profile,created) values(?,?,unixepoch())",
                [(clip.aid, p) for p in clip.profiles],
            )
            # #206 phase 2 : les jobs créés par la capture sont du live
            # (marquage non destructif par couple asset/profile).
            from . import job_origin

            for p in clip.profiles:
                job_origin.mark_origin(d, clip.aid, p, job_origin.LIVE)
        return sid


def acknowledge(folder: Path, parent: int):
    # A crash here can leave either file. The committed row is authoritative.
    for name in ("audio.wav", "clip.json"):
        (folder / name).unlink(missing_ok=True)
    folder.rmdir()
    os.fsync(parent)


def publish(folder: Path, clip: Clip, parent: int):
    wav = folder / "audio.wav"
    target = folder.parent / clip.aid
    if (
        wav.is_symlink()
        or not wav.is_file()
        or hashlib.sha256(wav.read_bytes()).hexdigest() != clip.sha
    ):
        raise ValueError("SPOOL.CHECKSUM")
    # Never replace an unrelated file. The additional name costs no audio copy.
    try:
        os.link(wav, target, follow_symlinks=False)
    except FileExistsError:
        if target.is_symlink() or not target.samefile(wav):
            raise
    os.fsync(parent)
    sid = register(clip)
    acknowledge(folder, parent)
    return sid


def recovery_key(item) -> tuple:
    clip = item[1]
    reference = clip.timeline or legacy_reference(clip.source, clip.start, clip.ms)
    position = (
        reference.start_sample
        if reference.start_sample is not None
        else reference.legacy_start
    )
    return (
        reference.clock_domain,
        position is None,
        position if position is not None else 0,
        clip.aid,
    )


def recover():
    from . import observability

    hot = root() / "hot"
    pending = []
    with directory(hot) as parent:
        for folder in hot.glob("pending-*"):
            if not re.fullmatch("pending-[a-f0-9]{32}", folder.name):
                continue
            aid = folder.name[8:]
            try:
                with directory(folder, True):
                    with db() as d:
                        row = d.execute(
                            "select sha,volume from assets where id=?", (aid,)
                        ).fetchone()
                    manifest = folder / "clip.json"
                    if manifest.is_symlink():
                        raise ValueError
                    if row and not (folder / "audio.wav").exists():
                        acknowledge(folder, parent)
                        continue
                    clip = Clip.model_validate_json(manifest.read_bytes())
                    if clip.aid != aid:
                        raise ValueError
                    if row:
                        wav = folder / "audio.wav"
                        if (
                            row[0] != clip.sha
                            or wav.is_symlink()
                            or hashlib.sha256(wav.read_bytes()).hexdigest() != clip.sha
                        ):
                            raise ValueError
                        # A missing local link can be reconstructed from the
                        # pending inode. Never resurrect a purged or moved clip.
                        if row["volume"] == "":
                            publish(folder, clip, parent)
                            observability.log_event(
                                "SPOOL.RECOVERED",
                                component="spool",
                                ids={"asset": aid, "sid": clip.sid},
                            )
                        else:
                            acknowledge(folder, parent)
                    else:
                        pending.append((folder, clip))
            except (ValueError, OSError, sqlite3.Error) as exc:
                # Ne jamais journaliser str(exc) ni le manifeste (contenu privé).
                observability.log_event(
                    "SPOOL.RECOVER_SKIP",
                    level="warning",
                    component="spool",
                    error_code="SPOOL.RECOVER_ERROR",
                    ids={"asset": aid},
                    kind=type(exc).__name__,
                )
                continue
        for folder, clip in sorted(pending, key=recovery_key):
            try:
                with directory(folder, True):
                    sid = publish(folder, clip, parent)
                    observability.log_event(
                        "SPOOL.RECOVERED",
                        component="spool",
                        ids={"asset": clip.aid, "sid": sid},
                    )
            except (ValueError, OSError, sqlite3.Error) as exc:
                observability.log_event(
                    "SPOOL.RECOVER_SKIP",
                    level="warning",
                    component="spool",
                    error_code="SPOOL.RECOVER_ERROR",
                    ids={"asset": clip.aid},
                    kind=type(exc).__name__,
                )
                continue
    return pending_count()


def pending_count():
    return sum(1 for _ in (root() / "hot").glob("pending-*"))


def pending_oldest_age() -> float | None:
    """#96 : âge en secondes du plus ancien clip en attente (None si vide)."""
    oldest = None
    for folder in (root() / "hot").glob("pending-*"):
        try:
            age = time.time() - folder.stat().st_mtime
        except OSError:
            continue
        if oldest is None or age > oldest:
            oldest = age
    return oldest
