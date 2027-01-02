"""#186 : migration du schéma SQLite v1 → v2 (jobs.created), transactionnelle,
idempotente, avec refus des schémas plus récents et rollback sur erreur.
Tests sur bases factices isolées, sans donnée utilisateur réelle."""

import re
import sqlite3
import time

import pytest

from ambient import core, jobs, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


def schema_rows(d):
    return d.execute(
        "select name,sql from sqlite_master where sql is not null order by name"
    ).fetchall()


def norm(rows):
    return [(r[0], re.sub(r"\s*([,()])\s*", r"\1", r[1])) for r in rows]


def make_v1_base():
    """Base neuve v2 rétrogradée en v1 (colonne created retirée)."""
    store.init()
    with store.db(True) as d:
        d.execute("alter table jobs drop column created")
        d.execute("pragma user_version=1")


def test_fresh_base_is_v2_with_created():
    store.init()
    with store.db() as d:
        assert d.execute("pragma user_version").fetchone()[0] == 2
        cols = [r[1] for r in d.execute("pragma table_info(jobs)")]
        assert "created" in cols


def test_migration_v1_to_v2_preserves_data():
    make_v1_base()
    with store.db(True) as d:
        sid = core.create(d, "Session v1")
        d.execute("insert into assets(id,sid,source) values('a',?,'mic')", (sid,))
        d.execute(
            "insert into jobs(asset,profile,state,due) values('a','tiny','pending',123.0)"
        )
    with store.db() as d:
        assert d.execute("pragma user_version").fetchone()[0] == 1
        assert "created" not in [r[1] for r in d.execute("pragma table_info(jobs)")]
    # La migration au démarrage (init) joue v1 → v2
    store.init()
    with store.db() as d:
        assert d.execute("pragma user_version").fetchone()[0] == 2
        assert "created" in [r[1] for r in d.execute("pragma table_info(jobs)")]
        row = d.execute("select created,due,state from jobs where asset='a'").fetchone()
        # Les jobs existants sont horodatés d'après due (approximation)
        assert row["created"] == 123.0
        assert row["due"] == 123.0
        assert row["state"] == "pending"
        # Données des autres tables préservées
        assert d.execute(
            "select title from sessions where id=?", (sid,)
        ).fetchone()[0] == "Session v1"


def test_migration_is_idempotent():
    make_v1_base()
    store.init()
    store.init()  # deuxième init : no-op, pas d'erreur
    with store.db() as d:
        assert d.execute("pragma user_version").fetchone()[0] == 2
        assert [r[1] for r in d.execute("pragma table_info(jobs)")].count("created") == 1


def test_migrated_schema_matches_fresh_v2():
    """La migration produit exactement le schéma d'une base neuve v2 —
    garantit le validateur from_source.py (comparaison normalisée)."""
    store.init()
    with store.db() as d:
        fresh = norm(schema_rows(d))
    make_v1_base()
    store.init()  # migre
    with store.db() as d:
        assert norm(schema_rows(d)) == fresh
        assert d.execute("pragma user_version").fetchone()[0] == 2


def test_refuses_newer_schema():
    store.init()
    with store.db(True) as d:
        d.execute("pragma user_version=99")
    with pytest.raises(RuntimeError, match="Schéma incompatible|plus récent"):
        store.init()
    # migrate_to_current refuse aussi directement les versions supérieures
    with store.db() as d:
        with pytest.raises(RuntimeError, match="plus récent"):
            store.migrate_to_current(d)


def test_rollback_on_inconsistent_v1():
    """Une base marquée v1 mais avec la colonne created déjà présente fait
    échouer le ALTER : la migration est annulée (rollback), user_version
    reste 1 et la base n'est pas corrompue."""
    store.init()
    with store.db(True) as d:
        d.execute("pragma user_version=1")  # v1 incohérent : created existe déjà
    with pytest.raises(sqlite3.OperationalError):
        store.init()
    with store.db() as d:
        assert d.execute("pragma user_version").fetchone()[0] == 1
        assert "created" in [r[1] for r in d.execute("pragma table_info(jobs)")]


def test_new_jobs_are_timestamped():
    store.init()
    with store.db(True) as d:
        sid = core.create(d)
        d.execute("insert into assets(id,sid,source) values('a',?,'mic')", (sid,))
        before = time.time()
        d.execute(
            "insert into jobs(asset,profile,state,created) values('a','tiny','pending',unixepoch())"
        )
        row = d.execute("select created from jobs where asset='a'").fetchone()
        assert before - 2 <= row["created"] <= time.time() + 2


def test_oldest_job_age():
    store.init()
    with store.db(True) as d:
        sid = core.create(d)
        d.execute("insert into assets(id,sid,source) values('a',?,'mic')", (sid,))
        d.execute("insert into assets(id,sid,source) values('b',?,'mic')", (sid,))
        d.execute(
            "insert into jobs(asset,profile,state,created) values('a','tiny','pending',?)",
            (time.time() - 120,),
        )
        d.execute(
            "insert into jobs(asset,profile,state,created) values('b','nano','running',?)",
            (time.time() - 30,),
        )
    age = jobs.oldest_job_age()
    assert age is not None and 119 < age < 125  # le plus ancien (120 s)
    with store.db(True) as d:
        d.execute("update jobs set state='completed'")
    assert jobs.oldest_job_age() is None  # file vide


def test_update_run_schema_migrations_v1_to_v2(tmp_path, monkeypatch):
    """#186 : run_schema_migrations (flux updater git) migre une base live
    v1 vers une source v2, de façon transactionnelle et idempotente."""
    from ambient import update

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "live"))
    store.init()
    live_db = store.root() / "hot/db"
    with store.db(True) as d:
        core.create(d, "Test")
        d.execute("alter table jobs drop column created")
        d.execute("pragma user_version=1")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "source"))
    store.init()
    source_db = store.root() / "hot/db"
    snapshot = tmp_path / "snapshot.db"
    assert update.run_schema_migrations(live_db, source_db, snapshot) is True
    assert update.get_user_version(live_db) == store.SCHEMA_VERSION
    assert update.compare_schemas(live_db, source_db)
    with sqlite3.connect(live_db) as d:
        assert d.execute("select title from sessions").fetchone()[0] == "Test"
    # Idempotent : deuxième passage sans écriture
    assert (
        update.run_schema_migrations(live_db, source_db, tmp_path / "snap2.db")
        is False
    )


def test_update_migration_applies_additive_tables_after_version_bump(
    tmp_path, monkeypatch
):
    """#142 : une base live v1 antérieure à un ajout additif (ici la table
    ``workers``, apparue sans bump de version) doit pouvoir rejoindre une
    source v2 : la migration de version enchaîne sur les ajouts additifs.

    Régression du déploiement réel : « Schéma différent après migration de
    version » sur une base installée avant #184.
    """
    from ambient import update

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "live"))
    store.init()
    live_db = store.root() / "hot/db"
    with store.db(True) as d:
        core.create(d, "Test")
        d.execute("alter table jobs drop column created")
        d.execute("drop table workers")
        d.execute("pragma user_version=1")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "source"))
    store.init()
    source_db = store.root() / "hot/db"
    assert update.run_schema_migrations(live_db, source_db, tmp_path / "snap.db") is True
    assert update.get_user_version(live_db) == store.SCHEMA_VERSION
    assert update.compare_schemas(live_db, source_db)
    with sqlite3.connect(live_db) as d:
        assert d.execute("select title from sessions").fetchone()[0] == "Test"
        assert d.execute(
            "select 1 from sqlite_master where name='workers'"
        ).fetchone()
        cols = [r[1] for r in d.execute("pragma table_info(jobs)")]
        assert "created" in cols
    # Idempotent : deuxième passage sans écriture
    assert (
        update.run_schema_migrations(live_db, source_db, tmp_path / "snap2.db")
        is False
    )


OLD_DDL_PRE_WORKERS = """
  create table if not exists config(id integer primary key,value text);
  create table if not exists sessions(id integer primary key,title text,body text default '',rev integer default 0,pin integer default 0,active real,created real);
  create virtual table if not exists search using fts5(body);
  create table if not exists ops(seq integer primary key,sid integer references sessions,rev integer,origin text,payload text,oid text unique,unique(sid,rev));
  create table if not exists assets(id text primary key,sid integer references sessions,source text,start real,ms integer,sha text,volume text default '',done real);
  create table if not exists jobs(id integer primary key,asset text references assets,profile text,state text default 'pending',tries integer default 0,due real default 0,result text,events text,unique(asset,profile));
  create table if not exists job_versions(id integer primary key,job_id integer references jobs,asset text,profile text,result text,events text,created real);
  create table if not exists runtime(key text primary key,value text);
  create table if not exists documents(sid integer references sessions,rev integer,kind text,source text,value text,primary key(sid,rev,kind,source));
  create table if not exists requests(sid integer references sessions,rev integer,kind text,source text,provider text,model text,tries integer default 0,due real default 0,primary key(sid,rev,kind,source));
  create table if not exists speakers(id integer primary key,alias text unique,name text);
  create table if not exists speaker_profiles(id integer primary key,alias text unique,name text,embedding blob,embedding_model text,created real,updated real);
  create table if not exists speaker_assignments(id integer primary key,sid integer references sessions,asset text references assets,alias text,profile_id integer references speaker_profiles,origin text,provenance text,created real);
  create index if not exists ready on jobs(profile,state,due);
  create index if not exists tracks on assets(sid,start);
  pragma user_version=1;
"""


def test_update_migration_from_genuine_old_ddl(tmp_path, monkeypatch):
    """#142 : base live construite avec le DDL d'origine d'une release
    installée avant #184/#186 (pas un artefact drop-column) : ALTER TABLE
    réécrit le texte du DDL, la comparaison normalisée doit l'accepter et
    les ajouts additifs (workers) ainsi que la migration v1 → v2 doivent
    s'appliquer. C'est le scénario du déploiement réel bloqué."""
    from ambient import update

    live_db = tmp_path / "live.db"
    with sqlite3.connect(live_db) as d:
        d.executescript(OLD_DDL_PRE_WORKERS)
        d.execute(
            "insert into sessions(id,title,body,rev,created) values(1,'Test','corps',0,0)"
        )
        d.execute(
            "insert into jobs(id,asset,profile,state,tries,due,result) "
            "values(1,'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','tiny','completed',0,0,'texte')"
        )
        d.commit()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "source"))
    store.init()
    source_db = store.root() / "hot/db"
    assert update.run_schema_migrations(live_db, source_db, tmp_path / "snap.db") is True
    assert update.get_user_version(live_db) == store.SCHEMA_VERSION
    assert update.compare_schemas(live_db, source_db)
    with sqlite3.connect(live_db) as d:
        assert d.execute("select title from sessions").fetchone()[0] == "Test"
        assert d.execute("select result from jobs").fetchone()[0] == "texte"
        assert d.execute(
            "select 1 from sqlite_master where name='workers'"
        ).fetchone()
        cols = [r[1] for r in d.execute("pragma table_info(jobs)")]
        assert "created" in cols


def test_migrate_command_line_deleguee_au_code_du_stage(tmp_path, monkeypatch):
    """#243 : la commande CLI interne `migrate` exécute run_schema_migrations.
    C'est elle que le stage exécute quand le code installé est plus ancien
    que le schéma source. Testée en sous-processus réel (python -m ambient)."""
    import os
    import subprocess as sp
    import sys
    from pathlib import Path

    from ambient import update

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "source"))
    store.init()
    source_db = store.root() / "hot/db"
    live_db = tmp_path / "live.db"
    with sqlite3.connect(live_db) as d:
        d.executescript(OLD_DDL_PRE_WORKERS)
        d.execute(
            "insert into sessions(id,title,body,rev,created) values(1,'Test','corps',0,0)"
        )
        d.execute(
            "insert into jobs(id,asset,profile,state,tries,due,result) "
            "values(1,'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','tiny','completed',0,0,'texte')"
        )
        d.commit()

    env = dict(
        os.environ,
        PYTHONPATH=str(Path(__file__).resolve().parent.parent),
        XDG_DATA_HOME=str(tmp_path / "cli"),
    )
    cmd = [
        sys.executable,
        "-m",
        "ambient",
        "migrate",
        "--live",
        str(live_db),
        "--source",
        str(source_db),
        "--snapshot",
        str(tmp_path / "snap.db"),
    ]
    r = sp.run(cmd, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert update.get_user_version(live_db) == store.SCHEMA_VERSION
    assert update.compare_schemas(live_db, source_db)
    with sqlite3.connect(live_db) as d:
        assert d.execute("select title from sessions").fetchone()[0] == "Test"
        assert d.execute("select result from jobs").fetchone()[0] == "texte"
        assert d.execute(
            "select 1 from sqlite_master where name='workers'"
        ).fetchone()
    # Idempotente : second passage sans erreur
    r = sp.run(cmd, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_migrate_command_line_propage_les_erreurs(tmp_path, monkeypatch):
    """#243 : une migration impossible en délégation doit sortir en erreur
    (code non nul) pour que l'updater applique son rollback existant."""
    import os
    import subprocess as sp
    import sys
    from pathlib import Path

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "source"))
    store.init()
    source_db = store.root() / "hot/db"
    with sqlite3.connect(source_db) as d:
        d.execute("pragma user_version=99")
        d.commit()
    live_db = tmp_path / "live.db"
    with sqlite3.connect(live_db) as d:
        d.executescript(OLD_DDL_PRE_WORKERS)
        d.commit()

    env = dict(
        os.environ,
        PYTHONPATH=str(Path(__file__).resolve().parent.parent),
        XDG_DATA_HOME=str(tmp_path / "cli"),
    )
    r = sp.run(
        [
            sys.executable,
            "-m",
            "ambient",
            "migrate",
            "--live",
            str(live_db),
            "--source",
            str(source_db),
            "--snapshot",
            str(tmp_path / "snap.db"),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0
    assert "Migration non compatible" in r.stderr
    # Arguments manquants : refus explicite
    r = sp.run(
        [sys.executable, "-m", "ambient", "migrate", "--live", str(live_db)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0
