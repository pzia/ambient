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
        cap = d.execute(
            "select value from runtime where key='capture:stats'"
        ).fetchone()
        capture_stats = json.loads(cap[0]) if cap else None
        failed = d.execute(
            "select count(*) from jobs where state='failed'"
        ).fetchone()[0]
        # #103 : purges bloquées par protection du seul exemplaire local.
        blocked = d.execute(
            "select value from runtime where key='purge:blocked'"
        ).fetchone()
        purge_blocked = int(blocked["value"]) if blocked else 0
        integrity = d.execute(
            "pragma quick_check" if deep else "select 'unchecked'"
        ).fetchone()[0]
    if not c.record:
        assessment = "capture_stopped"
    elif capture_stats is None:
        assessment = "unknown"
    elif capture_stats["state"] == "degraded":
        assessment = "capture_degraded"  # trames perdues, redémarrages, écritures
    elif capture_stats["state"] == "no_source":
        assessment = "no_source"
    elif failed:
        assessment = "stt_failure"  # capture saine mais jobs STT en échec
    else:
        # Capture saine : silence réel ou parole en cours, à affine r dans l'UI.
        assessment = "capture_ok"
    return dict(
        version="2.0.0-alpha.3",
        sqlite=sqlite3.sqlite_version,
        integrity=integrity,
        heavy_admission=jobs.admission(c.idle_seconds),
        pending_clips=spool.pending_count(),
        pending_oldest_age_s=spool.pending_oldest_age(),  # #96 : âge de la file
        capture=capture_stats,  # #96 : compteurs frames/tracks/écritures
        capture_assessment=assessment,  # #96 : silence/dégradé/échec STT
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
