import json
import shutil
import sqlite3
import time

from . import archive, audio, jobs, spool
from .store import db, rows, settings


def doctor(deep=False):
    with db() as d:
        c = settings(d)
        stats = rows(
            d, "select profile,state,count(*) as count from jobs group by profile,state"
        )
        r = d.execute("select value from runtime where key='pcm'").fetchone()
        integrity = d.execute(
            "pragma quick_check" if deep else "select 'unchecked'"
        ).fetchone()[0]
    return dict(
        version="2.0.0-alpha.1",
        sqlite=sqlite3.sqlite_version,
        integrity=integrity,
        heavy_admission=jobs.admission(c.idle_seconds),
        pending_clips=spool.pending_count(),
        space=audio.room(),
        ffmpeg=bool(shutil.which("ffmpeg")),
        sources=len(audio.sources()),
        mounted=not c.volume or c.volume in archive.volumes(),
        record=c.record,
        live=c.live,
        streams=sum(time.time() - t < 4 for t in json.loads(r[0])) if r else 0,
        models={p: jobs.available(p, deep) for p in ("tiny", "nano", "2b")},
        jobs=stats,
    )
