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
