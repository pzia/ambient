"""#206 : ventilation de la file STT par segment (profil, état).

Le backend expose pour chaque segment (profil, état) : count, arriéré audio
(backlog_seconds) et ancienneté du plus ancien job non terminé (oldest_age_s).
Les valeurs de segments différents ne doivent jamais être additionnées ou
attribuées au mauvais segment ; une métrique absente reste None.
"""

import time

import pytest

from ambient import store
from ambient.diagnostics import doctor


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()


def _seed():
    """Jobs avec des valeurs distinctes par profil et par état."""
    with store.db(True) as d:
        sid = d.execute("insert into sessions(body) values('')").lastrowid
        for aid, ms in (("a" * 32, 5000), ("b" * 32, 7000), ("c" * 32, 3000), ("d" * 32, 9000)):
            d.execute("insert into assets(id,sid,ms) values(?,?,?)", (aid, sid, ms))
        now = time.time()
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, 'tiny','pending',?)",
            ("a" * 32, now - 30),
        )
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, 'tiny','pending',?)",
            ("b" * 32, now - 10),
        )
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, 'tiny','running',?)",
            ("c" * 32, now - 5),
        )
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, 'nano','pending',?)",
            ("d" * 32, now - 60),
        )
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, '2b','completed',?)",
            ("a" * 32, now - 100),
        )


def _segment(report, profile, state):
    return next(
        j
        for j in report["jobs"]
        if j["profile"] == profile and j["state"] == state
    )


def test_breakdown_by_profile_and_state():
    _seed()
    report = doctor()
    tiny_pending = _segment(report, "tiny", "pending")
    assert tiny_pending["count"] == 2
    assert tiny_pending["backlog_seconds"] == pytest.approx(12.0)  # 5 s + 7 s
    assert tiny_pending["oldest_age_s"] == pytest.approx(30, abs=2)
    tiny_running = _segment(report, "tiny", "running")
    assert tiny_running["count"] == 1
    assert tiny_running["backlog_seconds"] == pytest.approx(3.0)
    assert tiny_running["oldest_age_s"] == pytest.approx(5, abs=2)
    nano_pending = _segment(report, "nano", "pending")
    assert nano_pending["count"] == 1
    assert nano_pending["backlog_seconds"] == pytest.approx(9.0)
    assert nano_pending["oldest_age_s"] == pytest.approx(60, abs=2)


def test_finished_segment_has_no_backlog_or_age():
    _seed()
    report = doctor()
    done = _segment(report, "2b", "completed")
    assert done["count"] == 1
    assert done["backlog_seconds"] == 0.0
    assert done["oldest_age_s"] is None  # absent, jamais converti en zéro


def test_global_total_is_sum_of_unfinished_segments():
    _seed()
    report = doctor()
    # 12 s (tiny pending) + 3 s (tiny running) + 9 s (nano pending)
    assert report["backlog_seconds"] == pytest.approx(24.0)
    assert report["oldest_job_age"] == pytest.approx(60, abs=2)


def test_missing_values_stay_none():
    with store.db(True) as d:
        sid = d.execute("insert into sessions(body) values('')").lastrowid
        # Asset sans durée audio (ms NULL) et job sans created (NULL)
        d.execute("insert into assets(id,sid,ms) values(?, ?, null)", ("e" * 32, sid))
        d.execute(
            "insert into jobs(asset,profile,state,created) values(?, 'tiny','pending',null)",
            ("e" * 32,),
        )
    report = doctor()
    segment = _segment(report, "tiny", "pending")
    assert segment["count"] == 1
    assert segment["backlog_seconds"] == 0.0  # somme vide → 0, count réel preserved
    assert segment["oldest_age_s"] is None  # created absent → indisponible
