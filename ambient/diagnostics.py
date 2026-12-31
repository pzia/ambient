import json
import shutil
import sqlite3

from . import archive, audio, jobs, latency, spool, workers
from .config import PROFILES
from .store import db, root, rows, settings


def doctor(deep=False):
    with db() as d:
        c = settings(d)
        timings = latency.summary(d)
        stats = rows(
            d, "select profile,state,count(*) as count from jobs group by profile,state"
        )
        empty = d.execute(
            "select count(*) from jobs where profile='tiny' and state='completed' and trim(coalesce(result,''))=''"
        ).fetchone()[0]
        r = d.execute("select value from runtime where key='pcm'").fetchone()
        # #103 : purges bloquées par protection du seul exemplaire local.
        blocked = d.execute(
            "select value from runtime where key='purge:blocked'"
        ).fetchone()
        purge_blocked = int(blocked["value"]) if blocked else 0
        integrity = d.execute(
            "pragma quick_check" if deep else "select 'unchecked'"
        ).fetchone()[0]
    return dict(
        version="2.0.0-alpha.3",
        sqlite=sqlite3.sqlite_version,
        integrity=integrity,
        heavy_admission=jobs.admission(c.idle_seconds),
        pending_clips=spool.pending_count(),
        space=audio.room(),
        purge_blocked=purge_blocked,  # #103 : purges bloquées (seul exemplaire)
        disk_free=shutil.disk_usage(root()).free,
        ffmpeg=bool(shutil.which("ffmpeg")),
        sources=len(audio.sources()),
        mounted=not c.volume or c.volume in archive.volumes(),
        record=c.record,
        live=c.live,
        streams=sum(0 <= audio.elapsed() - t < 4 for t in json.loads(r[0])) if r else 0,
        models={p: jobs.available(p, deep) for p in PROFILES},
        tiny_empty=empty,
        latency_ms=timings,
        jobs=stats,
        workers=workers.list_workers(),  # #96 : heartbeats/retries observables
    )
