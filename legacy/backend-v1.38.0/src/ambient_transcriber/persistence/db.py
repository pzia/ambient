from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..util import ensure_parent

PersistenceError = sqlite3.Error

def _connect(path: Path) -> sqlite3.Connection:
    ensure_parent(path)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=5000")
    return con


@contextmanager
def connection(path: Path) -> Iterator[sqlite3.Connection]:
    con = _connect(path)
    try:
        yield con
        if con.in_transaction:
            con.commit()
    finally:
        con.close()


@contextmanager
def read_connection(path: Path) -> Iterator[sqlite3.Connection]:
    """Connexion SQLite strictement en lecture pour les chemins UI/API chauds.

    Le mode query_only évite qu'une lecture accidentelle ne devienne un writer et
    réduit la contention avec les workers de transcription. La base est initialisée
    une seule fois par processus avant l'ouverture de la connexion.
    """
    con = sqlite3.connect(path, timeout=2)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    con.execute("PRAGMA busy_timeout=1500")
    try:
        yield con
    finally:
        con.close()


