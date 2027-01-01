"""#206 phase 2 : origine des jobs STT (live / retraitement).

Les jobs créés par la capture (spool) sont marqués ``live`` ; ceux touchés
par ``reprocess()`` sont marqués ``reprocess`` (l'action explicite redéfinit
l'origine). Le marqueur est additif (table ``runtime``, clé
``asset:profile``, aucun changement de schéma). Un job sans marqueur est
ventilé « unknown » dans les diagnostics — rien n'est inventé.
"""

import pytest

from ambient import audio, job_origin, jobs, store
from ambient.diagnostics import doctor


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()


def _segment(report, profile, state):
    return next(
        j
        for j in report["jobs"]
        if j["profile"] == profile and j["state"] == state
    )


def test_capture_jobs_marked_live():
    # audio.save passe par le spool : les jobs de capture sont du live.
    audio.save(b"ab" * 16000, "fake", 100.0, aid="a" * 32)
    with store.db() as d:
        origins = job_origin.origins_map(d)
        assert origins.get(f"{'a' * 32}:tiny") == job_origin.LIVE


def test_reprocess_marks_reprocess():
    audio.save(b"ab" * 16000, "fake", 100.0, aid="b" * 32)  # job tiny live
    # reprocess du même couple (asset, tiny) redéfinit l'origine en reprocess
    jobs.reprocess("b" * 32, "tiny")
    with store.db() as d:
        origins = job_origin.origins_map(d)
        assert origins.get(f"{'b' * 32}:tiny") == job_origin.REPROCESS
    # Retraitement d'un profil sans job existant : créé et marqué reprocess
    audio.save(b"cd" * 16000, "fake", 200.0, aid="c" * 32)
    with store.db(True) as d:
        d.execute("delete from jobs where asset=?", ("c" * 32,))
    jobs.reprocess("c" * 32, "nano")
    with store.db() as d:
        origins = job_origin.origins_map(d)
        assert origins.get(f"{'c' * 32}:nano") == job_origin.REPROCESS


def test_mark_origin_overwrite_is_explicit():
    with store.db(True) as d:
        sid = d.execute("insert into sessions(body) values('')").lastrowid
        d.execute("insert into assets(id,sid) values(?,?)", ("d" * 32, sid))
        asset = "d" * 32
        job_origin.mark_origin(d, asset, "tiny", job_origin.LIVE)
        # Non destructif par défaut : la capture ne re-marque pas
        job_origin.mark_origin(d, asset, "tiny", job_origin.REPROCESS)
        origins = job_origin.origins_map(d)
        assert origins[f"{asset}:tiny"] == job_origin.LIVE
        # overwrite=True : réservé à l'action explicite de retraitement
        job_origin.mark_origin(d, asset, "tiny", job_origin.REPROCESS, overwrite=True)
        origins = job_origin.origins_map(d)
        assert origins[f"{asset}:tiny"] == job_origin.REPROCESS


def test_doctor_breaks_down_by_origin():
    # e : job tiny live via la capture ; f : job live supprimé puis recréé en
    # retraitement nano ; h : job sans marqueur (indeterminé).
    audio.save(b"ab" * 16000, "fake", 100.0, aid="e" * 32)
    audio.save(b"cd" * 16000, "fake", 200.0, aid="f" * 32)
    with store.db(True) as d:
        d.execute("delete from jobs where asset=?", ("f" * 32,))
        sid = d.execute(
            "select sid from assets where id=?", ("e" * 32,)
        ).fetchone()["sid"]
        d.execute("insert into assets(id,sid,ms) values(?, ?, 1000)", ("h" * 32, sid))
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, '2b','pending',0)",
            ("h" * 32,),
        )
    jobs.reprocess("f" * 32, "nano")
    report = doctor()
    assert _segment(report, "tiny", "pending")["by_origin"] == {"live": 1}
    assert _segment(report, "nano", "pending")["by_origin"] == {"reprocess": 1}
    assert _segment(report, "2b", "pending")["by_origin"] == {"unknown": 1}


def test_unmarked_job_is_unknown_not_invented():
    with store.db(True) as d:
        sid = d.execute("insert into sessions(body) values('')").lastrowid
        d.execute("insert into assets(id,sid,ms) values(?, ?, 1000)", ("g" * 32, sid))
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, 'tiny','pending',0)",
            ("g" * 32,),
        )
    report = doctor()
    segment = _segment(report, "tiny", "pending")
    assert segment["by_origin"] == {job_origin.UNKNOWN: 1}
