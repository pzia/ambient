"""Tests du choix explicite et réversible de version STT (#80)."""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, audio, core, store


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


def test_select_asset_version_reversible():
    aid = "a" * 32
    sid = audio.save(b"a" * 32000, "mic", 100.0, aid=aid)
    with store.db(True) as d:
        d.execute(
            "update jobs set state='completed', result='bonjour' where asset=? and profile='tiny'",
            (aid,),
        )
        core.reconcile(d, sid, aid, "tiny", "bonjour")
        d.execute(
            "insert into jobs(asset,profile,state,result,tries,due) values(?,'nano','completed','bonjour le monde',1,0)",
            (aid,),
        )

    c = client()
    r = c.post(
        f"/api/v1/sessions/{sid}/assets/{aid}/select-version",
        json={"profile": "nano"},
    )
    assert r.status_code == 200
    assert r.json()["after"] == "bonjour le monde"
    assert c.get(f"/api/v1/sessions/{sid}").json()["body"] == "bonjour le monde"

    # Réversible : retour à tiny
    r2 = c.post(
        f"/api/v1/sessions/{sid}/assets/{aid}/select-version",
        json={"profile": "tiny"},
    )
    assert r2.status_code == 200
    assert r2.json()["after"] == "bonjour"
    assert c.get(f"/api/v1/sessions/{sid}").json()["body"] == "bonjour"


def test_select_asset_version_preserves_human_edit():
    aid = "b" * 32
    sid = audio.save(b"b" * 32000, "mic", 100.0, aid=aid)
    with store.db(True) as d:
        d.execute(
            "update jobs set state='completed', result='bonjour' where asset=? and profile='tiny'",
            (aid,),
        )
        core.reconcile(d, sid, aid, "tiny", "bonjour")
        d.execute(
            "insert into jobs(asset,profile,state,result,tries,due) values(?,'nano','completed','bonjour le monde',1,0)",
            (aid,),
        )
        s = core.session(d, sid)
        core.change(
            d,
            sid,
            core.Edit(
                oid="human:1",
                base=s["rev"],
                pos=0,
                before="bonjour",
                insert="bonjour humain",
            ),
            "human",
        )

    c = client()
    r = c.post(
        f"/api/v1/sessions/{sid}/assets/{aid}/select-version",
        json={"profile": "nano"},
    )
    assert r.status_code == 409
    assert c.get(f"/api/v1/sessions/{sid}").json()["body"] == "bonjour humain"
