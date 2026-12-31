"""Tests des identifiants et états de santé des workers (#154).

Un même composant ne doit jamais apparaître simultanément « retrying » et
« running » : identifiant canonique, absorption des anciennes lignes,
échéance de reprise effacée au rétablissement, signal périmé visible.
"""

import time

import pytest

from ambient import store, workers


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def test_worker_id_canonical():
    assert workers.worker_id("ambient.jobs") == "jobs"
    assert workers.worker_id("jobs") == "jobs"
    assert workers.worker_id("capture") == "capture"
    assert workers.worker_id("ambient.providers") == "providers"


@pytest.mark.parametrize(
    "module,short",
    [("ambient.jobs", "jobs"), ("ambient.providers", "providers"), ("ambient.archive", "archive")],
)
def test_failure_then_recovery_single_row(module, short):
    """Panne sous l'ancien nom puis signal de vie sous le nom court (#154)."""
    workers.record_retry(module, 2, 4.0, "WORKER.EXIT")
    rows = workers.list_workers()
    assert len(rows) == 1
    assert rows[0]["worker"] == short
    assert rows[0]["state"] == "retrying"
    assert rows[0]["next_retry_at"] is not None
    # Le délai de retry s'est écoulé : le heartbeat n'est plus throttlé.
    with store.db(True) as d:
        d.execute(
            "update workers set heartbeat=? where worker=?",
            (time.time() - workers.HEARTBEAT_INTERVAL - 1, short),
        )
    # Rétablissement : une seule ligne, échéance effacée, erreur historique conservée.
    workers.heartbeat(short)
    rows = workers.list_workers()
    assert len(rows) == 1
    assert rows[0]["worker"] == short
    assert rows[0]["state"] == "running"
    assert rows[0]["next_retry_at"] is None
    assert rows[0]["last_error_code"] == "WORKER.EXIT"


def test_legacy_contradictory_rows_collapsed_on_read():
    """Anciennes lignes « ambient.jobs » + « jobs » : une seule ligne affichée."""
    now = time.time()
    with store.db(True) as d:
        workers._ensure(d)
        d.execute(
            "insert into workers(worker,state,heartbeat,retry_count,next_retry_at,last_error_code,updated)"
            " values('ambient.jobs','retrying',?,2,?,'WORKER.EXIT',?)",
            (now - 100, now + 4, now - 100),
        )
        d.execute(
            "insert into workers(worker,state,heartbeat,retry_count,updated)"
            " values('jobs','running',?,0,?)",
            (now, now),
        )
    rows = workers.list_workers()
    assert len(rows) == 1
    assert rows[0]["worker"] == "jobs"
    assert rows[0]["state"] == "running"  # état le plus récent
    assert rows[0]["last_error_code"] == "WORKER.EXIT"  # erreur historique conservée


def test_write_absorbs_legacy_rows():
    now = time.time()
    with store.db(True) as d:
        workers._ensure(d)
        d.execute(
            "insert into workers(worker,state,last_error_code,updated)"
            " values('ambient.providers','retrying','WORKER.EXIT',?)",
            (now - 50,),
        )
    workers.record_retry("ambient.providers", 1, 2.0, "WORKER.EXIT")
    with store.db() as d:
        names = [r[0] for r in d.execute("select worker from workers").fetchall()]
    assert names == ["providers"]


def test_stale_heartbeat_flagged():
    now = time.time()
    with store.db(True) as d:
        workers._ensure(d)
        d.execute(
            "insert into workers(worker,state,heartbeat,retry_count,updated)"
            " values('jobs','running',?,0,?)",
            (now - 60, now - 60),
        )
        d.execute(
            "insert into workers(worker,state,heartbeat,retry_count,updated)"
            " values('archive','running',?,0,?)",
            (now, now),
        )
        d.execute(
            "insert into workers(worker,state,retry_count,updated)"
            " values('providers','retrying',0,?)",
            (now - 60,),
        )
    rows = {r["worker"]: r for r in workers.list_workers()}
    assert rows["jobs"]["stale"] is True  # running sans signal de vie récent
    assert rows["archive"]["stale"] is False
    assert rows["providers"]["stale"] is False  # retrying n'est pas « running »


def test_dead_then_restart():
    workers.record_dead("ambient.archive", "WORKER.EXIT")
    rows = workers.list_workers()
    assert rows[0]["worker"] == "archive"
    assert rows[0]["state"] == "dead"
    # Redémarrage : nouveau processus, signal de vie à nouveau.
    workers.heartbeat("archive")
    rows = workers.list_workers()
    assert len(rows) == 1
    assert rows[0]["state"] == "running"
    assert rows[0]["stale"] is False
    assert rows[0]["last_error_code"] == "WORKER.EXIT"


def test_heartbeat_throttle_still_applies():
    workers.heartbeat("jobs")
    with store.db(True) as d:
        first = d.execute(
            "select heartbeat from workers where worker='jobs'"
        ).fetchone()[0]
    workers.heartbeat("jobs")  # throttlé : pas de réécriture
    with store.db(True) as d:
        second = d.execute(
            "select heartbeat from workers where worker='jobs'"
        ).fetchone()[0]
    assert first == second
