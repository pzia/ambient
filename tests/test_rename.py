"""Tests du renommage manuel des sessions (#115, phase 1)."""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()


def test_rename_updates_title_only():
    with store.db(True) as d:
        sid = core.create(d, "Ancien titre")
        core.change(d, sid, core.Edit(oid="1", base=0, pos=0, before="", insert="texte"))
        before = core.session(d, sid)
        title = core.rename(d, sid, "  Nouveau titre  ")
        after = core.session(d, sid)
        assert title == "Nouveau titre"  # strip appliqué
        assert after["title"] == "Nouveau titre"
        assert after["body"] == before["body"]
        assert after["rev"] == before["rev"]


def test_rename_validation():
    with store.db(True) as d:
        sid = core.create(d)
        with pytest.raises(ValueError):
            core.rename(d, sid, "   ")  # vide après strip
        with pytest.raises(ValueError):
            core.rename(d, sid, "x" * 201)  # trop long
        core.rename(d, sid, "x" * 200)  # juste à la borne : OK
        with pytest.raises(KeyError):
            core.rename(d, 9999, "titre")


def test_rename_rest():
    c = TestClient(
        api.app,
        base_url=api.URL,
        headers={"Authorization": "Bearer " + access.token()},
    )
    sid = c.post("/api/v1/sessions").json()
    r = c.put(f"/api/v1/sessions/{sid}/title", json={"title": "Réunion projet"})
    assert r.status_code == 200
    assert r.json() == {"id": sid, "title": "Réunion projet"}
    # Persisté dans le détail et la liste.
    assert c.get(f"/api/v1/sessions/{sid}").json()["title"] == "Réunion projet"
    assert c.get("/api/v1/sessions").json()[0]["title"] == "Réunion projet"
    # Erreurs typées.
    assert c.put(f"/api/v1/sessions/{sid}/title", json={"title": "  "}).status_code == 422
    assert (
        c.put(f"/api/v1/sessions/{sid}/title", json={"title": "x" * 201}).status_code
        == 422
    )
    assert c.put("/api/v1/sessions/9999/title", json={"title": "t"}).status_code == 404
    # body/rev intacts après renommage.
    c.post(
        f"/api/v1/sessions/{sid}/operations",
        json={"oid": "1", "base": 0, "pos": 0, "before": "", "insert": "corps"},
    )
    rev_before = c.get(f"/api/v1/sessions/{sid}").json()["rev"]
    c.put(f"/api/v1/sessions/{sid}/title", json={"title": "Autre"})
    s = c.get(f"/api/v1/sessions/{sid}").json()
    assert s["rev"] == rev_before and s["body"] == "corps"
