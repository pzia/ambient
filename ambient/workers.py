"""État observable des workers (#96) : heartbeats, retries bornés, liveness.

La table ``workers`` est créée paresseusement (données d'observability,
perte acceptables au redémarrage). Les heartbeats sont throttlés pour ne
pas écrire à chaque itération de boucle.
"""

import time

from .store import db, rows

HEARTBEAT_INTERVAL = 5.0
# #154 : au-delà de 3 intervalles sans signal de vie, un worker « running »
# est périmé (processus vraisemblablement arrêté sans record_dead).
WORKER_STALE_S = 3 * HEARTBEAT_INTERVAL


def worker_id(name: str) -> str:
    """Identifiant stable d'un worker (#154) : nom court canonique.

    Les boucles publient des noms courts (« jobs ») tandis que la supervision
    utilisait ``task.__module__`` (« ambient.jobs ») : deux lignes contradictoires
    pour le même composant. Tout identifiant est ramené à sa forme canonique.
    """
    return name.rsplit(".", 1)[-1] if name.startswith("ambient.") else name


def _ensure(d):
    d.execute(
        """create table if not exists workers(
        worker text primary key, state text, heartbeat real,
        retry_count integer default 0, next_retry_at real,
        last_error_code text, updated real)"""
    )


def _absorb_legacy(d, canonical: str):
    """Fusionne puis supprime les anciennes lignes contradictoires (#154).

    Le code d'erreur historique est préservé sur la ligne canonique si elle
    n'en a pas déjà un.
    """
    for row in d.execute(
        "select worker,last_error_code from workers where worker like 'ambient.%'"
    ).fetchall():
        if worker_id(row["worker"]) != canonical:
            continue
        if row["last_error_code"]:
            d.execute(
                "update workers set last_error_code=coalesce(last_error_code,?)"
                " where worker=?",
                (row["last_error_code"], canonical),
            )
        d.execute("delete from workers where worker=?", (row["worker"],))


def heartbeat(worker: str):
    """Marque un worker vivant ; écriture throttlée à HEARTBEAT_INTERVAL.

    Best-effort : l'observability ne doit jamais tuer un worker, même si la
    base est la cause de la panne. Au rétablissement (#154), l'échéance de
    reprise est effacée ; le code d'erreur historique est conservé.
    """
    try:
        now = time.time()
        canonical = worker_id(worker)
        with db(True) as d:
            _ensure(d)
            row = d.execute(
                "select heartbeat from workers where worker=?", (canonical,)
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
                " heartbeat=excluded.heartbeat, updated=excluded.updated,"
                " next_retry_at=null",
                (canonical, now, now),
            )
            _absorb_legacy(d, canonical)
    except Exception:
        pass


def record_retry(worker: str, attempt: int, delay: float, error_code: str):
    """Enregistre un retry borné avec backoff observable (best-effort)."""
    try:
        now = time.time()
        canonical = worker_id(worker)
        with db(True) as d:
            _ensure(d)
            d.execute(
                "insert into workers(worker,state,heartbeat,retry_count,next_retry_at,"
                " last_error_code,updated) values(?, 'retrying', ?, ?, ?, ?, ?)"
                " on conflict(worker) do update set state='retrying',"
                " heartbeat=excluded.heartbeat, retry_count=excluded.retry_count,"
                " next_retry_at=excluded.next_retry_at,"
                " last_error_code=excluded.last_error_code, updated=excluded.updated",
                (canonical, now, attempt, now + delay, error_code, now),
            )
            _absorb_legacy(d, canonical)
    except Exception:
        pass


def record_dead(worker: str, error_code: str):
    """Marque un worker comme définitivement arrêté (best-effort)."""
    try:
        canonical = worker_id(worker)
        with db(True) as d:
            _ensure(d)
            d.execute(
                "insert into workers(worker,state,retry_count,last_error_code,updated)"
                " values(?, 'dead', 6, ?, ?)"
                " on conflict(worker) do update set state='dead',"
                " last_error_code=excluded.last_error_code, updated=excluded.updated",
                (canonical, error_code, time.time()),
            )
            _absorb_legacy(d, canonical)
    except Exception:
        pass


def list_workers() -> list[dict]:
    """État courant des workers ; liste vide si la table n'existe pas encore.

    #154 : les anciennes lignes contradictoires sont fusionnées par identifiant
    canonique (état le plus récent, code d'erreur historique conservé) et un
    worker « running » sans signal de vie récent est marqué ``stale``.
    """
    import sqlite3

    with db() as d:
        try:
            raw = rows(d, "select * from workers order by worker")
        except sqlite3.OperationalError:
            return []
    now = time.time()
    merged: dict[str, dict] = {}
    for row in raw:
        canonical = worker_id(row["worker"])
        current = merged.get(canonical)
        if current is None or (row["updated"] or 0) > (current["updated"] or 0):
            if current and current.get("last_error_code") and not row["last_error_code"]:
                row = {**row, "last_error_code": current["last_error_code"]}
            merged[canonical] = {**row, "worker": canonical}
        elif row["last_error_code"] and not current.get("last_error_code"):
            current["last_error_code"] = row["last_error_code"]
    result = []
    for canonical in sorted(merged):
        row = dict(merged[canonical])
        row["stale"] = bool(
            row["state"] == "running"
            and row["heartbeat"]
            and now - row["heartbeat"] > WORKER_STALE_S
        )
        result.append(row)
    return result
