"""Tests de la supervision des workers observable (#96, phase 3)."""

import time

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, store, workers


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def test_heartbeat_retry_dead_cycle():
    workers.heartbeat("jobs")
    w = {x["worker"]: x for x in workers.list_workers()}["jobs"]
    assert w["state"] == "running"
    assert w["heartbeat"]
    workers.record_retry("jobs", 3, 8.0, "WORKER.EXIT")
    w = {x["worker"]: x for x in workers.list_workers()}["jobs"]
    assert w["state"] == "retrying"
    assert w["retry_count"] == 3
    assert w["last_error_code"] == "WORKER.EXIT"
    assert w["next_retry_at"] > time.time()
    workers.record_dead("jobs", "WORKER.EXIT")
    w = {x["worker"]: x for x in workers.list_workers()}["jobs"]
    assert w["state"] == "dead"


def test_list_workers_empty_before_any_heartbeat():
    assert workers.list_workers() == []


def test_list_jobs_typed_and_paginated():
    from ambient import audio

    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)
    audio.save(b"b" * 32000, "fake", 200.0, aid="b" * 32)
    c = client()
    body = c.get("/api/v1/jobs").json()
    assert body["total"] == 2
    assert len(body["items"]) == 2
    assert body["offset"] == 0 and body["limit"] == 100
    item = body["items"][0]
    assert {"id", "asset", "sid", "profile", "state", "tries", "due"} <= set(item)
    assert item["state"] == "pending" and item["profile"] == "tiny"
    # Filtres
    assert c.get("/api/v1/jobs?state=completed").json()["total"] == 0
    assert c.get("/api/v1/jobs?profile=tiny").json()["total"] == 2
    assert c.get("/api/v1/jobs?profile=nano").json()["total"] == 0
    # Pagination
    assert len(c.get("/api/v1/jobs?limit=1&offset=0").json()["items"]) == 1
    assert len(c.get("/api/v1/jobs?limit=1&offset=1").json()["items"]) == 1
    assert c.get("/api/v1/jobs?limit=1").json()["total"] == 2


def test_get_job_typed_and_not_found():
    from ambient import audio

    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)
    c = client()
    jid = c.get("/api/v1/jobs").json()["items"][0]["id"]
    r = c.get(f"/api/v1/jobs/{jid}")
    assert r.status_code == 200
    assert r.json()["id"] == jid
    r = c.get("/api/v1/jobs/9999")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"


def test_workers_endpoint_typed():
    workers.heartbeat("jobs")
    workers.record_retry("archive", 2, 4.0, "WORKER.EXIT")
    r = client().get("/api/v1/workers")
    assert r.status_code == 200
    items = {w["worker"]: w for w in r.json()["items"]}
    assert items["jobs"]["state"] == "running"
    assert items["jobs"]["heartbeat"]
    assert items["archive"]["state"] == "retrying"
    assert items["archive"]["retry_count"] == 2
    assert items["archive"]["next_retry_at"]
    assert items["archive"]["last_error_code"] == "WORKER.EXIT"


def test_doctor_exposes_workers():
    from ambient.diagnostics import doctor

    workers.heartbeat("jobs")
    report = doctor()
    assert any(w["worker"] == "jobs" for w in report["workers"])


def test_supervise_records_retry_and_dead(monkeypatch):
    from ambient import __main__ as cli
    from ambient import jobs

    def fail():
        raise OSError("PRIVATE")

    monkeypatch.setattr(jobs, "step", fail)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        cli.os, "_exit", lambda _: (_ for _ in ()).throw(SystemExit())
    )
    with pytest.raises(SystemExit):
        cli.supervise(jobs.run)
    w = {x["worker"]: x for x in workers.list_workers()}["jobs"]
    assert w["state"] == "dead"
    assert w["retry_count"] == 6
    assert w["last_error_code"] == "WORKER.EXIT"
    assert w["next_retry_at"] is None


@pytest.mark.parametrize("name", ["jobs", "providers", "archive"])
def test_worker_id_unification_and_recovery(name):
    workers.record_retry(f"ambient.{name}", 2, 10.0, "WORKER.EXIT")
    w = {x["worker"]: x for x in workers.list_workers()}[name]
    assert w["state"] == "retrying"
    assert w["next_retry_at"] is not None

    # Immediate heartbeat after retry must not be throttled and must clear next_retry_at
    workers.heartbeat(name)
    all_w = workers.list_workers()
    assert [x["worker"] for x in all_w].count(name) == 1
    w = {x["worker"]: x for x in all_w}[name]
    assert w["state"] == "running"
    assert w["retry_count"] == 0
    assert w["next_retry_at"] is None
    assert w["last_error_code"] == "WORKER.EXIT"


def test_legacy_contradictory_rows_deduplicated():
    with store.db(True) as d:
        workers._ensure(d)
        d.execute(
            "insert into workers(worker,state,heartbeat,retry_count,next_retry_at,last_error_code,updated)"
            " values('ambient.jobs', 'retrying', 100.0, 2, 110.0, 'WORKER.EXIT', 100.0)"
        )
        d.execute(
            "insert into workers(worker,state,heartbeat,retry_count,next_retry_at,last_error_code,updated)"
            " values('jobs', 'running', 200.0, 0, NULL, NULL, 200.0)"
        )
    all_w = workers.list_workers()
    assert len(all_w) == 1
    assert all_w[0]["worker"] == "jobs"
    assert all_w[0]["state"] == "running"


def test_restart_after_dead_clears_retry_deadline():
    workers.record_dead("ambient.providers", "WORKER.EXIT")
    w = {x["worker"]: x for x in workers.list_workers()}["providers"]
    assert w["state"] == "dead"
    assert w["next_retry_at"] is None

    workers.heartbeat("providers")
    w = {x["worker"]: x for x in workers.list_workers()}["providers"]
    assert w["state"] == "running"
    assert w["retry_count"] == 0
    assert w["next_retry_at"] is None
