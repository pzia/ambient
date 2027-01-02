"""Métrologie : store applicatif de logs centralisé (#265, prérequis P-1 beta).

En plus du JSONL stderr/journald (#96), chaque événement structuré est
persisté dans une base SQLite dédiée (``root()/logs/metro.db``) : centralisation
requêtable, indépendante de la configuration journald du système.

**Règle de conservation (#265, arbitrage mainteneur 2027-01-02) :
< 12 h ET < 1 M entrées.** Une entrée n'est conservée que si son âge est
strictement inférieur à 12 heures ET si le store reste sous 1 000 000
d'entrées (« 1M » = 1 million d'entrées) ; au-delà, les plus anciennes sont
purgées. La purge est applicative, bornée et throttlée — aucune conservation
au-delà de ces deux seuils.

Sûreté : les enregistrements stockés sont ceux déjà expurgés par
``observability.log_event`` (clés sensibles, chemins privés, bearer, JWT).
Les fonctions publiques ne lèvent jamais : la journalisation ne doit pas
casser le flot applicatif ; les erreurs d'écriture sont comptées
(``write_errors()``) et exposées dans doctor.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from .store import root

LOG_RETENTION_S = 12 * 3600  # < 12 h
LOG_MAX_ENTRIES = 1_000_000  # < 1 M entrées (1M = 1 million d'entrées)
PURGE_INTERVAL_S = 60.0  # throttle de purge par processus
METRIC_INTERVAL_S = 60.0  # échantillonnage des métriques continues

_SCHEMA = """
create table if not exists logs(
  seq integer primary key autoincrement,
  ts real not null,
  event text not null,
  level text,
  component text,
  version text,
  ids text,
  duration_ms real,
  error_code text,
  extra text
);
create index if not exists logs_ts on logs(ts);
"""

# Champs stockés en colonnes ; le reste part dans ``extra`` (JSON).
_COLUMNS = ("event", "level", "component", "version", "ids", "duration_ms", "error_code")

_local = threading.local()
_lock = threading.Lock()
_last_purge = 0.0
_write_errors = 0


def _path() -> Path:
    folder = root() / "logs"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder / "metro.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_path(), timeout=8)
    conn.execute("pragma journal_mode=wal")
    conn.execute("pragma busy_timeout=8000")
    return conn


def _db() -> sqlite3.Connection:
    # Connexion par thread, rattachée au chemin courant : la racine peut
    # changer (tests isolés par XDG_DATA_HOME) et une connexion périmée
    # lireait l'ancienne base.
    path = _path()
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != path:
        if conn is not None:
            conn.close()
        conn = _connect()
        conn.executescript(_SCHEMA)
        _local.conn = conn
        _local.path = path
    return conn


def write_errors() -> int:
    with _lock:
        return _write_errors


def _bump_errors() -> None:
    global _write_errors
    with _lock:
        _write_errors += 1


def purge(now: float | None = None) -> None:
    """Purge inconditionnelle : < 12 h ET < 1 M entrées (les plus récentes
    sont conservées). Ne lève jamais."""
    now = time.time() if now is None else now
    try:
        with _db() as d:
            # Âge strictement inférieur à 12 h : une entrée dont l'âge
            # atteint 12 h est purgée.
            d.execute("delete from logs where ts <= ?", (now - LOG_RETENTION_S,))
            d.execute(
                "delete from logs where seq <= "
                "(select seq from logs order by seq desc limit 1 offset ?)",
                (LOG_MAX_ENTRIES,),
            )
    except Exception:
        _bump_errors()


def maybe_purge(now: float | None = None) -> None:
    """Purge throttlée (au plus une fois par minute et par processus)."""
    global _last_purge
    now = time.time() if now is None else now
    with _lock:
        if now - _last_purge < PURGE_INTERVAL_S:
            return
        _last_purge = now
    purge(now)


def record_event(record: dict, now: float | None = None) -> None:
    """Persiste un événement déjà expurgé. Ne lève jamais.

    La structure est ré-expurgée à l'écriture (chemins privés, bearer, JWT
    n'importe où dans une valeur) : le store est sûr au repos, pas seulement
    à la collecte.
    """
    from . import observability

    now = time.time() if now is None else now
    try:
        record = observability.redact_structure(record)
        extra = {k: v for k, v in record.items() if k not in _COLUMNS and k != "timestamp"}
        d = _db()
        d.execute(
            "insert into logs(ts,event,level,component,version,ids,duration_ms,"
            "error_code,extra) values(?,?,?,?,?,?,?,?,?)",
            (
                now,
                str(record.get("event", "")),
                record.get("level"),
                record.get("component"),
                record.get("version"),
                json.dumps(record.get("ids"), ensure_ascii=False)
                if record.get("ids") is not None
                else None,
                record.get("duration_ms"),
                record.get("error_code"),
                json.dumps(extra, ensure_ascii=False) if extra else None,
            ),
        )
        d.commit()
        maybe_purge(now)
    except Exception:
        _bump_errors()


def _row_to_record(row) -> dict:
    ts, event, level, component, version, ids, duration_ms, error_code, extra = row
    from datetime import UTC, datetime

    record = {
        "event": event,
        "level": level,
        "timestamp": datetime.fromtimestamp(ts, UTC).isoformat(timespec="milliseconds"),
        "component": component,
        "version": version,
    }
    if ids:
        record["ids"] = json.loads(ids)
    if duration_ms is not None:
        record["duration_ms"] = duration_ms
    if error_code:
        record["error_code"] = error_code
    if extra:
        record.update(json.loads(extra))
    return record


def collect(
    window_s: float = LOG_RETENTION_S,
    max_entries: int = LOG_MAX_ENTRIES,
    max_bytes: int = 64 * 1024 * 1024,
    now: float | None = None,
):
    """Lit le store applicatif. Retourne ``(records, manifeste)``.

    Les entrées les plus récentes sont conservées en priorité ; le manifeste
    signale toute troncature (aucun export ne passe pour complet s'il ne l'est
    pas). ``source: "store"`` dans le manifeste.
    """
    from datetime import UTC, datetime

    def iso(epoch):
        return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="milliseconds")

    now = time.time() if now is None else now
    since = now - window_s
    manifest = {
        "source": "store",
        "window_minutes": window_s / 60,
        "requested_since": iso(since),
        "collected_at": iso(now),
        "max_bytes": max_bytes,
        "max_lines": max_entries,
        "retention": {"max_age_s": LOG_RETENTION_S, "max_entries": LOG_MAX_ENTRIES},
    }
    try:
        rows = _db().execute(
            "select ts,event,level,component,version,ids,duration_ms,error_code,extra"
            " from logs where ts >= ? and ts <= ? order by seq",
            (since, now),
        ).fetchall()
    except Exception as exc:
        _bump_errors()
        manifest.update({"status": "error", "error": type(exc).__name__})
        return [], manifest
    kept: list[tuple[float, dict]] = []
    total = 0
    truncated = False
    for row in reversed(rows):
        record = _row_to_record(row)
        size = len(json.dumps(record, ensure_ascii=False)) + 1
        if len(kept) >= max_entries or total + size > max_bytes:
            truncated = True
            break
        kept.append((row[0], record))
        total += size
    kept.reverse()
    epochs = [ts for ts, _ in kept]
    manifest.update(
        {
            "status": "ok" if kept else "vide",
            "truncated": truncated,
            "lines": len(kept),
            "bytes": total,
            "coverage": {
                "oldest": iso(min(epochs)) if epochs else None,
                "newest": iso(max(epochs)) if epochs else None,
            },
            "services": {"store": {"status": "ok" if kept else "vide", "lines": len(kept)}},
        }
    )
    return [record for _, record in kept], manifest


def count(now: float | None = None) -> int:
    """Nombre d'entrées courantes (après purge d'âge). Ne lève jamais."""
    now = time.time() if now is None else now
    try:
        return _db().execute(
            "select count(*) from logs where ts >= ?", (now - LOG_RETENTION_S,)
        ).fetchone()[0]
    except Exception:
        _bump_errors()
        return -1


class StderrMeter:
    """Capture bornée du stderr natif : **métadonnées seulement** (#265).

    Le flux est drainé en continu (sinon le fils bloque sur un pipe plein),
    mais seuls des compteurs sont journalisés — jamais de texte natif, qui
    peut contenir chemins privés ou noms de périphériques (choix de non-fuite
    #137 étendu). ``feed`` est appelable directement dans les tests.
    """

    def __init__(self) -> None:
        self.bytes = 0
        self.lines = 0

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.bytes += len(chunk)
        self.lines += chunk.count(b"\n")

    def drain(self, stream) -> None:
        try:
            while True:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    break
                self.feed(chunk)
        except Exception:
            pass

    def log(self, process: str, component: str, returncode: int | None = None) -> None:
        """Journalise les compteurs ; silencieux si rien n'a été émis."""
        if not self.bytes and not self.lines:
            return
        from . import observability

        observability.log_event(
            "PROCESS.STDERR",
            level="warning" if self.bytes else "info",
            component=component,
            process=process,
            stderr_bytes=self.bytes,
            stderr_lines=self.lines,
            returncode=returncode,
        )


def sample_system_metrics() -> None:
    """Émet ``METRIC.SYSTEM`` : RSS/CPU du processus, charge, files de jobs (#265)."""
    import psutil

    from . import observability
    from .store import db

    proc = psutil.Process()
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = None
    with db() as d:
        pending = d.execute("select count(*) from jobs where state='pending'").fetchone()[0]
        running = d.execute("select count(*) from jobs where state='running'").fetchone()[0]
    observability.log_event(
        "METRIC.SYSTEM",
        component="metro",
        rss_bytes=proc.memory_info().rss,
        cpu_percent=proc.cpu_percent(interval=None),
        load1=load1,
        jobs_pending=pending,
        jobs_running=running,
    )


def start_metrics_sampler(interval_s: float = METRIC_INTERVAL_S) -> threading.Thread:
    """Thread daemon échantillonnant les métriques continues (#265)."""

    def loop() -> None:
        while True:
            try:
                sample_system_metrics()
            except Exception:
                _bump_errors()
            time.sleep(interval_s)

    thread = threading.Thread(target=loop, daemon=True, name="metro-metrics")
    thread.start()
    return thread
