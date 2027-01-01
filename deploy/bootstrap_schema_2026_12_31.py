#!/usr/bin/env python3
"""Bootstrap unique du schéma pour #142, référence #144 avec workers (#122).

Cet utilitaire débloque un ancien updater qui refuse les tables additives
``job_versions``, ``speaker_profiles``, ``speaker_assignments`` et ``workers``.
Le dry-run est le défaut. ``--apply`` exige les services arrêtés et une
sauvegarde SQLite neuve. Toute différence autre que ces ajouts est refusée.
Ne pas réutiliser ce script pour une autre révision de schéma.
"""

import argparse
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ALLOWED_ADDITIONS = frozenset(
    {"job_versions", "speaker_profiles", "speaker_assignments", "workers"}
)
UNITS = ("ambient-api", "ambient-core")
SCHEMA_SQL = """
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
"""


def schema_objects(d: sqlite3.Connection) -> dict[tuple[str, str], str]:
    rows = d.execute(
        "select type,name,sql from sqlite_master where sql is not null"
    ).fetchall()
    return {(row[0], row[1]): row[2] for row in rows}


def reference_objects() -> dict[tuple[str, str], str]:
    with sqlite3.connect(":memory:") as d:
        d.executescript(SCHEMA_SQL)
        return schema_objects(d)


def connect_readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def schema_diff(
    live: dict[tuple[str, str], str], reference: dict[tuple[str, str], str]
) -> tuple[dict[tuple[str, str], str], list[str], list[str]]:
    missing = {key: sql for key, sql in reference.items() if key not in live}
    extra = sorted(name for (_, name) in live.keys() - reference.keys())
    modified = sorted(
        key[1]
        for key in live.keys() & reference.keys()
        if live[key] != reference[key]
    )
    return missing, extra, modified


def validate_diff(
    missing: dict[tuple[str, str], str], extra: list[str], modified: list[str]
) -> None:
    if extra:
        raise RuntimeError(
            "Objets live absents de la référence : " + ", ".join(extra)
        )
    if modified:
        raise RuntimeError("Objets modifiés refusés : " + ", ".join(modified))
    unsupported = sorted(
        name
        for (object_type, name) in missing
        if object_type != "table" or name not in ALLOWED_ADDITIONS
    )
    if unsupported:
        raise RuntimeError("Ajouts inattendus refusés : " + ", ".join(unsupported))


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def backup_database(live_path: Path, backup_path: Path) -> None:
    if backup_path.exists():
        raise RuntimeError(f"La sauvegarde existe déjà : {backup_path}")
    if not backup_path.parent.is_dir():
        raise RuntimeError(f"Répertoire de sauvegarde absent : {backup_path.parent}")
    with connect_readonly(live_path) as live, sqlite3.connect(backup_path) as backup:
        live.backup(backup)
        if backup.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Intégrité invalide dans la sauvegarde")
    backup_path.chmod(0o600)
    with backup_path.open("rb") as f:
        os.fsync(f.fileno())
    sync_dir(backup_path.parent)


def active_services() -> list[str]:
    active = []
    for unit in UNITS:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            active.append(unit)
        elif result.returncode != 3:
            detail = result.stderr.strip() or f"code {result.returncode}"
            raise RuntimeError(f"État illisible pour {unit} : {detail}")
    return active


def apply_migration(
    live_path: Path,
    backup_path: Path,
    reference: dict[tuple[str, str], str],
) -> list[str]:
    active = active_services()
    if active:
        raise RuntimeError(
            "Services encore actifs : "
            + ", ".join(active)
            + ". Les arrêter avant --apply."
        )
    backup_database(live_path, backup_path)
    with sqlite3.connect(live_path) as d:
        try:
            d.execute("begin immediate")
            missing, extra, modified = schema_diff(schema_objects(d), reference)
            validate_diff(missing, extra, modified)
            ordered = sorted(missing.items(), key=lambda item: item[0][1])
            for (_, name), sql in ordered:
                d.execute(sql)
                print(f"Table ajoutée : {name}")
            if schema_objects(d) != reference:
                raise RuntimeError("Schéma différent de la référence après migration")
            if d.execute("pragma integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Intégrité SQLite invalide après migration")
            d.commit()
        except BaseException:
            d.rollback()
            raise
    return sorted(name for (_, name) in missing)


def default_db() -> Path:
    data_home = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    return data_home / "ambient/hot/db"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=default_db())
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    live_path = args.db.expanduser()
    backup_path = args.backup.expanduser()

    try:
        if not live_path.is_file():
            raise RuntimeError(f"Base live absente : {live_path}")
        reference = reference_objects()
        with connect_readonly(live_path) as d:
            version = d.execute("pragma user_version").fetchone()[0]
            if version != 1:
                raise RuntimeError(f"user_version inattendu : {version}")
            if d.execute("pragma integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Intégrité SQLite invalide avant migration")
            missing, extra, modified = schema_diff(schema_objects(d), reference)
        validate_diff(missing, extra, modified)
        names = sorted(name for (_, name) in missing)
        if not names:
            print("Schéma déjà compatible, aucune migration nécessaire.")
            return 0
        print("Ajouts prévus : " + ", ".join(names))
        if not args.apply:
            print(
                "Dry-run sans écriture. "
                "Relancer avec --apply et une sauvegarde neuve."
            )
            return 0
        apply_migration(live_path, backup_path, reference)
        print(f"Migration validée. Sauvegarde conservée : {backup_path}")
        print("Relancer ensuite ambient update avec le SHA de fusion du correctif.")
        return 0
    except (
        OSError,
        RuntimeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
