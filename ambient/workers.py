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


def heartbeat(worker: str):
    """Marque un worker vivant ; écriture throttlée à HEARTBEAT_INTERVAL.

    Best-effort : l'observability ne doit jamais tuer un worker, même si la
    base est la cause de la panne.
    """
    try:
        now = time.time()
        with db(True) as d:
            _ensure(d)
            row = d.execute(
                "select heartbeat from workers where worker=?", (worker,)
            ).fetchone()
            if (
                row
                and row["heartbeat"]
                and now - row["heartbeat"] < HEARTBEAT_INTERVAL
            ):
                return
            d.execute(
                "insert into workers(worker,state,heartbeat,updated) values(?, 'running', ?, ?)"
                " on conflict(worker) do update set state='running',"
                " heartbeat=excluded.heartbeat, updated=excluded.updated",
                (worker, now, now),
            )
    except Exception:
        pass


def record_retry(worker: str, attempt: int, delay: float, error_code: str):
    """Enregistre un retry borné avec backoff observable (best-effort)."""
    try:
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
        with db(True) as d:
            _ensure(d)
            d.execute(
                "insert into workers(worker,state,retry_count,last_error_code,updated)"
                " values(?, 'dead', 6, ?, ?)"
                " on conflict(worker) do update set state='dead',"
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
            return rows(d, "select * from workers order by worker")
        except sqlite3.OperationalError:
            return []
