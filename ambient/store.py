import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import Settings
from .timeline import migrate_legacy

WORKERS_DDL = """create table if not exists workers(
        worker text primary key, state text, heartbeat real,
        retry_count integer default 0, next_retry_at real,
        last_error_code text, updated real)"""

SCHEMA_VERSION = 2  # #186 : v2 ajoute jobs.created (horodatage de création)


def root():
    return Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "ambient"


@contextmanager
def db(write=False):
    d = sqlite3.connect(root() / "hot/db", timeout=8, isolation_level=None)
    try:
        d.row_factory = sqlite3.Row
        d.execute("pragma foreign_keys=on")
        with d:
            d.execute("begin immediate" if write else "begin")
            yield d
    finally:
        d.close()


def init():
    for p in ("", "hot", "models", "archive"):
        (root() / p).mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(root() / "hot/db") as d:
        d.row_factory = sqlite3.Row
        d.execute("pragma journal_mode=wal")
        if d.execute("pragma user_version").fetchone()[0] > SCHEMA_VERSION:
            raise RuntimeError("Schéma incompatible")
        d.executescript("""
  begin immediate;
  create table if not exists config(id integer primary key,value text);
  create table if not exists sessions(id integer primary key,title text,body text default '',rev integer default 0,pin integer default 0,active real,created real);
  create virtual table if not exists search using fts5(body);
  create table if not exists ops(seq integer primary key,sid integer references sessions,rev integer,origin text,payload text,oid text unique,unique(sid,rev));
  create table if not exists assets(id text primary key,sid integer references sessions,source text,start real,ms integer,sha text,volume text default '',done real);
  create table if not exists jobs(id integer primary key,asset text references assets,profile text,state text default 'pending',tries integer default 0,due real default 0,result text,events text,created real,unique(asset,profile));
  create table if not exists job_versions(id integer primary key,job_id integer references jobs,asset text,profile text,result text,events text,created real);
  create table if not exists runtime(key text primary key,value text);
  create table if not exists documents(sid integer references sessions,rev integer,kind text,source text,value text,primary key(sid,rev,kind,source));
  create table if not exists requests(sid integer references sessions,rev integer,kind text,source text,provider text,model text,tries integer default 0,due real default 0,primary key(sid,rev,kind,source));
  create table if not exists speakers(id integer primary key,alias text unique,name text);
  create table if not exists speaker_profiles(id integer primary key,alias text unique,name text,embedding blob,embedding_model text,created real,updated real);
  create table if not exists speaker_assignments(id integer primary key,sid integer references sessions,asset text references assets,alias text,profile_id integer references speaker_profiles,origin text,provenance text,created real);
  create table if not exists workers(
        worker text primary key, state text, heartbeat real,
        retry_count integer default 0, next_retry_at real,
        last_error_code text, updated real);
  create index if not exists ready on jobs(profile,state,due);
  create index if not exists tracks on assets(sid,start);
  commit;
  """)
        d.execute(
            "insert or ignore into config values(1,?)", (Settings().model_dump_json(),)
        )
        migrate_legacy(d)
        # #115 phase 1 : migre l'état ouvert/fermé depuis les valeurs `active`
        # existantes (table runtime, aucun changement de schéma).
        from . import core

        core.migrate_active_to_target(d)
        # #186 : migre le schéma v1 → v2 (jobs.created), transactionnel et
        # idempotent. Les bases neuves sont déjà en v2 après le script ci-dessus.
        migrate_to_current(d)


def migrate_to_current(d) -> None:
    """#186 : migre la base au schéma courant, de façon transactionnelle et
    idempotente. v1 → v2 : ajout de ``jobs.created`` (horodatage de création,
    ``due`` approxime la date des jobs existants). Refuse les schémas plus
    récents que ce binaire (refus des changements destructeurs).
    """
    version = d.execute("pragma user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Schéma v{version} plus récent que ce binaire (v{SCHEMA_VERSION})"
        )
    if version == SCHEMA_VERSION:
        return  # idempotent : déjà à jour
    if version == 0:
        # Base neuve : init() vient de créer les tables au schéma v2.
        d.execute(f"pragma user_version={SCHEMA_VERSION}")
        return
    if version == 1:
        with d:  # transaction : commit à la sortie, rollback en cas d'erreur
            d.execute("alter table jobs add column created real")
            d.execute("update jobs set created=due where created is null")
            d.execute(f"pragma user_version={SCHEMA_VERSION}")
        return
    raise RuntimeError(f"Migration inconnue depuis le schéma v{version}")


def settings(d):
    return Settings.model_validate_json(
        d.execute("select value from config").fetchone()[0]
    )


def rows(d, sql, *params):
    return [dict(r) for r in d.execute(sql, params)]
