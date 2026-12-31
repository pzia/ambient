"""État observable des workers (#96) : heartbeats, retries bornés, liveness.

La table ``workers`` est créée paresseusement (données d'observability,
perte acceptables au redémarrage). Les heartbeats sont throttlés pour ne
pas écrire à chaque itération de boucle.
"""

import time

from .store import db, rows

HEARTBEAT_INTERVAL = 5.0


def _ensure(d):
    d.execute(
        """create table if not exists workers(
        worker text primary key, state text, heartbeat real,
        retry_count integer default 0, next_retry_at real,
        last_error_code text, updated real)"""
    )


def normalize_worker_id(worker: str) -> str:
    """Normalise un identifiant de worker (ex. 'ambient.jobs' -> 'jobs')."""
    return worker.removeprefix("ambient.")


def heartbeat(worker: str):
    """Marque un worker vivant ; écriture throttlée à HEARTBEAT_INTERVAL.

    Best-effort : l'observability ne doit jamais tuer un worker, même si la
    base est la cause de la panne.
    """
    try:
        worker = normalize_worker_id(worker)
        now = time.time()
        with db(True) as d:
            _ensure(d)
            row = d.execute(
                "select state, heartbeat from workers where worker=?", (worker,)
            ).fetchone()
            if (
                row
                and row["state"] == "running"
                and row["heartbeat"]
                and now - row["heartbeat"] < HEARTBEAT_INTERVAL
            ):
                return
            d.execute(
                "insert into workers(worker,state,heartbeat,retry_count,next_retry_at,updated)"
                " values(?, 'running', ?, 0, NULL, ?)"
                " on conflict(worker) do update set state='running',"
                " heartbeat=excluded.heartbeat, retry_count=0,"
                " next_retry_at=NULL, updated=excluded.updated",
                (worker, now, now),
            )
    except Exception:
        pass


def record_retry(worker: str, attempt: int, delay: float, error_code: str):
    """Enregistre un retry borné avec backoff observable (best-effort)."""
    try:
        worker = normalize_worker_id(worker)
        now = time.time()
        with db(True) as d:
            _ensure(d)
            d.execute(
                "insert into workers(worker,state,heartbeat,retry_count,next_retry_at,"
                " last_error_code,updated) values(?, 'retrying', ?, ?, ?, ?, ?)"
                " on conflict(worker) do update set state='retrying',"
                " heartbeat=excluded.heartbeat, retry_count=excluded.retry_count,"
                " next_retry_at=excluded.next_retry_at,"
                " last_error_code=excluded.last_error_code, updated=excluded.updated",
                (worker, now, attempt, now + delay, error_code, now),
            )
    except Exception:
        pass


def record_dead(worker: str, error_code: str):
    """Marque un worker comme définitivement arrêté (best-effort)."""
    try:
        worker = normalize_worker_id(worker)
        with db(True) as d:
            _ensure(d)
            d.execute(
                "insert into workers(worker,state,retry_count,next_retry_at,last_error_code,updated)"
                " values(?, 'dead', 6, NULL, ?, ?)"
                " on conflict(worker) do update set state='dead',"
                " retry_count=6, next_retry_at=NULL,"
                " last_error_code=excluded.last_error_code, updated=excluded.updated",
                (worker, error_code, time.time()),
            )
    except Exception:
        pass


def list_workers() -> list[dict]:
    """État courant des workers ; liste vide si la table n'existe pas encore."""
    import sqlite3

    with db() as d:
        try:
            raw = rows(d, "select * from workers order by worker")
        except sqlite3.OperationalError:
            return []

    by_id: dict[str, dict] = {}
    for w in raw:
        cid = normalize_worker_id(w["worker"])
        entry = {**w, "worker": cid}
        prev = by_id.get(cid)
        if prev is None or (entry.get("updated") or 0) >= (prev.get("updated") or 0):
            by_id[cid] = entry
    return [by_id[k] for k in sorted(by_id)]
