"""#150 : la scission préserve les associations audio et STT.

Avant le fix, split() réassignait les jobs vers le PREMIER asset de la
nouvelle session : avec deux travaux Tiny, SQLite refusait la scission
(unicité asset,profile) ; avec Tiny+Nano, les travaux se retrouvaient
silencieusement sur le mauvais extrait. Les jobs sont liés à leur asset
par identifiant : aucun réassignement n'est nécessaire.
"""

import uuid

import pytest

from ambient import core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()


def make_session(d, title, body):
    sid = core.create(d, title)
    if body:
        core.change(
            d,
            sid,
            core.Edit(oid=f"init-{uuid.uuid4().hex}", base=0, pos=0, before="", insert=body),
        )
    return sid


def anchor_asset(d, sid, asset_id, pos, text):
    """Crée un asset ancré à pos dans la session via un edit audio:.

    Suit le pattern de tests/test_sessions_ops.py : base = rev courant et
    origin="append" pour que anchors() enregistre le span.
    """
    rev = d.execute("select rev from sessions where id=?", (sid,)).fetchone()[0]
    d.execute(
        "insert or ignore into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
        (asset_id, sid, "mic", float(pos), len(text) * 100, "x" * 64),
    )
    core.change(
        d,
        sid,
        core.Edit(oid=f"audio:{asset_id}", base=rev, pos=pos, before="", insert=text),
        "append",
    )


def make_job(d, asset_id, profile, state="completed"):
    d.execute(
        "insert into jobs(asset,profile,state,tries,result) values(?,?,?,?,?)",
        (asset_id, profile, state, 0, "texte " + profile if state == "completed" else None),
    )


def job_asset(d, job_id):
    return d.execute("select asset from jobs where id=?", (job_id,)).fetchone()[0]


def test_split_two_tiny_jobs_keeps_each_on_its_asset():
    """Deux travaux Tiny de part et d'autre de la coupure : la scission
    réussit et chaque job reste lié à SON asset (#150)."""
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        anchor_asset(d, sid, "asset1", 0, "Bonjour ")
        anchor_asset(d, sid, "asset2", 8, "au revoir")
        make_job(d, "asset1", "tiny")
        make_job(d, "asset2", "tiny")
        job1 = d.execute("select id from jobs where asset='asset1'").fetchone()[0]
        job2 = d.execute("select id from jobs where asset='asset2'").fetchone()[0]

        new_sid = core.split(d, sid, 8)

        # Les assets sont réassignés selon leur ancre.
        assert d.execute("select sid from assets where id='asset1'").fetchone()[0] == sid
        assert d.execute("select sid from assets where id='asset2'").fetchone()[0] == new_sid
        # Chaque job reste lié à SON asset d'origine.
        assert job_asset(d, job1) == "asset1"
        assert job_asset(d, job2) == "asset2"


def test_split_tiny_and_nano_jobs_stay_on_their_own_assets():
    """Tiny sur l'asset avant la coupure, Nano sur l'asset après : aucun
    travail ne doit migrer vers l'autre extrait (#150)."""
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        anchor_asset(d, sid, "asset1", 0, "Bonjour ")
        anchor_asset(d, sid, "asset2", 8, "au revoir")
        make_job(d, "asset1", "tiny")
        make_job(d, "asset2", "nano")
        job1 = d.execute("select id from jobs where asset='asset1'").fetchone()[0]
        job2 = d.execute("select id from jobs where asset='asset2'").fetchone()[0]

        core.split(d, sid, 8)

        assert job_asset(d, job1) == "asset1"
        assert job_asset(d, job2) == "asset2"
        # Les résultats sont conservés sur les bons jobs.
        assert d.execute("select result from jobs where id=?", (job1,)).fetchone()[0] == "texte tiny"
        assert d.execute("select result from jobs where id=?", (job2,)).fetchone()[0] == "texte nano"


def test_split_preserves_pending_jobs():
    """Les travaux en attente suivent aussi leur asset à travers la scission."""
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        anchor_asset(d, sid, "asset1", 0, "Bonjour ")
        anchor_asset(d, sid, "asset2", 8, "au revoir")
        make_job(d, "asset1", "tiny", state="pending")
        make_job(d, "asset2", "tiny", state="pending")
        job1 = d.execute("select id from jobs where asset='asset1'").fetchone()[0]
        job2 = d.execute("select id from jobs where asset='asset2'").fetchone()[0]

        core.split(d, sid, 8)

        assert job_asset(d, job1) == "asset1"
        assert job_asset(d, job2) == "asset2"
        assert d.execute("select state from jobs where id=?", (job1,)).fetchone()[0] == "pending"
        assert d.execute("select state from jobs where id=?", (job2,)).fetchone()[0] == "pending"


def test_split_preserves_job_versions():
    """Les versions d'un job restent liées à leur job et leur asset."""
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        anchor_asset(d, sid, "asset1", 0, "Bonjour ")
        anchor_asset(d, sid, "asset2", 8, "au revoir")
        make_job(d, "asset1", "tiny")
        make_job(d, "asset2", "tiny")
        job1 = d.execute("select id from jobs where asset='asset1'").fetchone()[0]
        job2 = d.execute("select id from jobs where asset='asset2'").fetchone()[0]
        d.execute(
            "insert into job_versions(job_id,asset,profile,result,created) values(?,?,?,?,?)",
            (job1, "asset1", "tiny", "v1", 0.0),
        )
        d.execute(
            "insert into job_versions(job_id,asset,profile,result,created) values(?,?,?,?,?)",
            (job2, "asset2", "tiny", "v2", 0.0),
        )

        core.split(d, sid, 8)

        v1 = d.execute("select asset from job_versions where job_id=?", (job1,)).fetchone()[0]
        v2 = d.execute("select asset from job_versions where job_id=?", (job2,)).fetchone()[0]
        assert v1 == "asset1"
        assert v2 == "asset2"


def test_split_speaker_assignments_follow_their_asset():
    """Les assignments locuteurs (sid + asset) suivent leur asset déplacé."""
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        anchor_asset(d, sid, "asset1", 0, "Bonjour ")
        anchor_asset(d, sid, "asset2", 8, "au revoir")
        d.execute(
            "insert into speaker_assignments(sid,asset,alias,origin,provenance,created) values(?,?,?,?,?,?)",
            (sid, "asset2", "amelie", "manual", "test", 0.0),
        )

        new_sid = core.split(d, sid, 8)

        row = d.execute(
            "select sid from speaker_assignments where asset='asset2'"
        ).fetchone()
        assert row[0] == new_sid
