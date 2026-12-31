"""Tests pour le retraitement ciblé STT et la comparaison des moteurs (#29, #74)."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, jobs, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def make_session(title="Session", body="Bonjour"):
    with store.db(True) as d:
        sid = core.create(d, title)
        if body:
            core.change(
                d, sid, core.Edit(oid=f"init-{uuid.uuid4().hex}", base=0, pos=0, before="", insert=body)
            )
        return sid


def make_asset(sid, aid=None):
    aid = aid or uuid.uuid4().hex
    with store.db(True) as d:
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            (aid, sid, "mic", 0, 1000, "x" * 64),
        )
    return aid


def test_reprocess_creates_job():
    sid = make_session()
    aid = make_asset(sid)
    jid = jobs.reprocess(aid, "tiny")
    with store.db() as d:
        job = d.execute("select * from jobs where id=?", (jid,)).fetchone()
        assert job["asset"] == aid
        assert job["profile"] == "tiny"
        assert job["state"] == "pending"


def test_reprocess_resets_existing_job():
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "tiny", "completed", "ancien résultat"),
        )
    jid = jobs.reprocess(aid, "tiny")
    with store.db() as d:
        job = d.execute("select * from jobs where id=?", (jid,)).fetchone()
        assert job["state"] == "pending"
        assert job["result"] is None


def test_reprocess_archives_previous_version_and_events():
    """#74 : la version précédente (texte + événements) est archivée dans
    job_versions dès la réinitialisation, pas perdue."""
    sid = make_session()
    aid = make_asset(sid)
    events = json.dumps([{"type": "commit", "words": [{"text": "ancien"}]}])
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result,events) values(?,?,?,?,?)",
            (aid, "tiny", "completed", "ancien résultat", events),
        )
    jid = jobs.reprocess(aid, "tiny")
    versions = jobs.job_versions(aid, "tiny")
    assert len(versions) == 1
    assert versions[0]["result"] == "ancien résultat"
    assert versions[0]["events"] == events
    with store.db() as d:
        job = d.execute("select result,events from jobs where id=?", (jid,)).fetchone()
        assert job["result"] is None and job["events"] is None


def test_reprocess_twice_keeps_all_versions():
    """#74 : deux passages du même profil laissent job_versions rempli
    (reproduction #29)."""
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result,events) values(?,?,?,?,?)",
            (aid, "tiny", "completed", "v1", '["e1"]'),
        )
    jid = jobs.reprocess(aid, "tiny")
    # Second passage : le job reprocessé devient completed avec v2.
    with store.db(True) as d:
        d.execute(
            "update jobs set state='completed',result=?,events=? where id=?",
            ("v2", '["e2"]', jid),
        )
    jobs.reprocess(aid, "tiny")
    versions = jobs.job_versions(aid, "tiny")
    results = [v["result"] for v in versions]
    assert "v1" in results
    assert "v2" in results
    assert len(versions) == 2


def test_reprocess_keeps_version_even_if_new_pass_fails():
    """#74 : l'archive est conservée si le nouveau passage échoue ou est
    annulé — elle est écrite dès la réinitialisation."""
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "tiny", "completed", "v1"),
        )
    jid = jobs.reprocess(aid, "tiny")
    # Simule un échec : le job repasse en failed sans résultat.
    with store.db(True) as d:
        d.execute("update jobs set state='failed',tries=2 where id=?", (jid,))
    versions = jobs.job_versions(aid, "tiny")
    assert len(versions) == 1
    assert versions[0]["result"] == "v1"


def test_reprocess_rejects_running_job():
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state) values(?,?,?)",
            (aid, "tiny", "running"),
        )
    with pytest.raises(ValueError):
        jobs.reprocess(aid, "tiny")


def test_reprocess_rejects_unknown_asset():
    with pytest.raises(KeyError):
        jobs.reprocess("unknown", "tiny")


def test_finish_archives_previous_version(monkeypatch):
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "tiny", "running", "version 1"),
        )
        job = d.execute("select id from jobs where asset=?", (aid,)).fetchone()
    # Mock reconcile pour éviter les complexité de reconciliation
    monkeypatch.setattr(core, "reconcile", lambda *a, **k: None)
    with store.db(True) as d:
        j = {"id": job["id"], "sid": sid, "asset": aid, "profile": "tiny"}
        core.finish(d, j, "version 2")
    versions = jobs.job_versions(aid, "tiny")
    assert len(versions) == 1
    assert versions[0]["result"] == "version 1"
    with store.db() as d:
        current = d.execute("select result from jobs where id=?", (job["id"],)).fetchone()
        assert current["result"] == "version 2"


def test_job_versions_empty_for_new_job():
    sid = make_session()
    aid = make_asset(sid)
    jobs.reprocess(aid, "tiny")
    assert jobs.job_versions(aid, "tiny") == []


def test_compare_engines():
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "tiny", "completed", "texte tiny"),
        )
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "nano", "completed", "texte nano"),
        )
    result = jobs.compare_engines(aid)
    assert result["tiny"]["result"] == "texte tiny"
    assert result["nano"]["result"] == "texte nano"
    assert result["2b"] is None


# --- Tests API ---


def test_api_reprocess():
    c = client()
    sid = make_session()
    aid = make_asset(sid)
    r = c.post(f"/api/v1/assets/{aid}/reprocess", json={"profile": "tiny"})
    assert r.status_code == 200
    assert r.json() > 0


def test_api_reprocess_not_found():
    c = client()
    r = c.post("/api/v1/assets/unknown/reprocess", json={"profile": "tiny"})
    assert r.status_code == 404


def test_api_reprocess_conflict():
    c = client()
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state) values(?,?,?)",
            (aid, "tiny", "running"),
        )
    r = c.post(f"/api/v1/assets/{aid}/reprocess", json={"profile": "tiny"})
    assert r.status_code == 409


def test_api_versions():
    c = client()
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "tiny", "completed", "v1"),
        )
        job = d.execute("select id from jobs where asset=?", (aid,)).fetchone()
        d.execute(
            "insert into job_versions(job_id,asset,profile,result,created) values(?,?,?,?,?)",
            (job["id"], aid, "tiny", "v0", 1000),
        )
    r = c.get(f"/api/v1/assets/{aid}/versions?profile=tiny")
    assert r.status_code == 200
    versions = r.json()
    assert len(versions) == 1
    assert versions[0]["result"] == "v0"


def test_api_compare():
    c = client()
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "tiny", "completed", "tiny text"),
        )
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,?,?,?)",
            (aid, "2b", "completed", "2b text"),
        )
    r = c.get(f"/api/v1/assets/{aid}/compare")
    assert r.status_code == 200
    result = r.json()
    assert result["tiny"]["result"] == "tiny text"
    assert result["2b"]["result"] == "2b text"
    assert result["nano"] is None
