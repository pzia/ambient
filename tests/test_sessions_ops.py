"""Tests pour les opérations de sessions : fusion, split, continuation (#28)."""

import uuid

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, store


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


def make_session(d, title, body):
    sid = core.create(d, title)
    if body:
        core.change(
            d,
            sid,
            core.Edit(oid=f"init-{uuid.uuid4().hex}", base=0, pos=0, before="", insert=body),
        )
    return sid


def test_merge_concatenates_text():
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
        rev = core.merge(d, sid1, sid2)
        s = core.session(d, sid1)
        assert s["body"] == "Bonjour\nAu revoir"
        assert s["rev"] == rev


def test_merge_marks_source_as_merged():
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
        core.merge(d, sid1, sid2)
        row = d.execute(
            "select value from runtime where key=?", (f"merged:{sid2}",)
        ).fetchone()
        assert row is not None
        assert row[0] == str(sid1)
        s2 = core.session(d, sid2)
        assert "fusionnée" in s2["title"]


def test_merge_reassigns_assets():
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            ("asset1", sid2, "mic", 0, 1000, "x" * 64),
        )
        core.merge(d, sid1, sid2)
        asset = d.execute("select sid from assets where id='asset1'").fetchone()
        assert asset[0] == sid1


def test_merge_rejects_self_merge():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Texte")
        with pytest.raises(core.Conflict):
            core.merge(d, sid, sid)


def test_merge_rejects_already_merged():
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
        make_session(d, "Session 3", "Autre")
        core.merge(d, sid1, sid2)
        with pytest.raises(core.Conflict):
            core.merge(d, sid1, sid2)


def test_split_divides_text():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        new_sid = core.split(d, sid, 8)
        s1 = core.session(d, sid)
        s2 = core.session(d, new_sid)
        assert s1["body"] == "Bonjour "
        assert s2["body"] == "au revoir"


def test_split_creates_new_session():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        new_sid = core.split(d, sid, 8)
        assert new_sid != sid
        s2 = core.session(d, new_sid)
        assert "suite" in s2["title"]


def test_split_marks_audit():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        new_sid = core.split(d, sid, 8)
        row = d.execute(
            "select value from runtime where key=?", (f"split:{sid}:{new_sid}",)
        ).fetchone()
        assert row is not None
        assert row[0] == "8"


def test_split_rejects_invalid_position():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour")
        with pytest.raises(core.Conflict):
            core.split(d, sid, 0)
        with pytest.raises(core.Conflict):
            core.split(d, sid, 100)


def test_split_rejects_already_split():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        core.split(d, sid, 8)
        with pytest.raises(core.Conflict):
            core.split(d, sid, 4)


def test_continue_session_reopens_closed():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Texte")
        d.execute("update sessions set active=? where id=?", (1000, sid))
        rev = core.continue_session(d, sid)
        s = core.session(d, sid)
        assert s["active"] is not None
        assert s["active"] > 1000
        assert s["rev"] == rev


def test_continue_session_rejects_active():
    with store.db(True) as d:
        sid = make_session(d, "Session", "Texte")
        d.execute("update sessions set active=? where id=?", (9999999999, sid))
        with pytest.raises(core.Conflict):
            core.continue_session(d, sid)


def test_merge_preserves_anchors():
    """Les ancrages audio restent intègres après fusion."""
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            ("asset1", sid2, "mic", 0, 1000, "x" * 64),
        )
        core.change(
            d,
            sid2,
            core.Edit(oid="audio:asset1", base=1, pos=0, before="", insert="Au revoir"),
            "append",
        )
        core.merge(d, sid1, sid2)
        spans = core.anchors(d, sid1)
        assert "asset1" in spans
        assert spans["asset1"][0] >= len("Bonjour\n")


def test_split_preserves_anchors():
    """Les ancrages audio sont réassignés correctement après split."""
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            ("asset1", sid, "mic", 0, 1000, "x" * 64),
        )
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            ("asset2", sid, "mic", 1000, 1000, "y" * 64),
        )
        core.change(
            d, sid, core.Edit(oid="audio:asset1", base=1, pos=0, before="", insert="Bonjour"), "append"
        )
        core.change(
            d, sid, core.Edit(oid="audio:asset2", base=2, pos=8, before="", insert="au revoir"), "append"
        )
        new_sid = core.split(d, sid, 8)
        a1 = d.execute("select sid from assets where id='asset1'").fetchone()
        a2 = d.execute("select sid from assets where id='asset2'").fetchone()
        assert a1[0] == sid
        assert a2[0] == new_sid


# --- Tests API REST ---


def test_api_merge():
    c = client()
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
    r = c.post(f"/api/v1/sessions/{sid1}/merge", json={"source_sid": sid2})
    assert r.status_code == 200
    s = c.get(f"/api/v1/sessions/{sid1}").json()
    assert s["body"] == "Bonjour\nAu revoir"


def test_api_merge_conflict():
    c = client()
    with store.db(True) as d:
        sid1 = make_session(d, "Session 1", "Bonjour")
        sid2 = make_session(d, "Session 2", "Au revoir")
    c.post(f"/api/v1/sessions/{sid1}/merge", json={"source_sid": sid2})
    r = c.post(f"/api/v1/sessions/{sid1}/merge", json={"source_sid": sid2})
    assert r.status_code == 409


def test_api_merge_not_found():
    c = client()
    r = c.post("/api/v1/sessions/999/merge", json={"source_sid": 998})
    assert r.status_code == 404


def test_api_split():
    c = client()
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour au revoir")
    r = c.post(f"/api/v1/sessions/{sid}/split", json={"pos": 8})
    assert r.status_code == 200
    new_sid = r.json()
    s1 = c.get(f"/api/v1/sessions/{sid}").json()
    s2 = c.get(f"/api/v1/sessions/{new_sid}").json()
    assert s1["body"] == "Bonjour "
    assert s2["body"] == "au revoir"


def test_api_split_invalid_pos():
    c = client()
    with store.db(True) as d:
        sid = make_session(d, "Session", "Bonjour")
    r = c.post(f"/api/v1/sessions/{sid}/split", json={"pos": 0})
    assert r.status_code == 409


def test_api_continue():
    c = client()
    with store.db(True) as d:
        sid = make_session(d, "Session", "Texte")
        d.execute("update sessions set active=? where id=?", (1000, sid))
    r = c.post(f"/api/v1/sessions/{sid}/continue")
    assert r.status_code == 200
    s = c.get(f"/api/v1/sessions/{sid}").json()
    assert s["active"] is not None
    assert s["active"] > 1000


def test_api_continue_already_active():
    c = client()
    with store.db(True) as d:
        sid = make_session(d, "Session", "Texte")
        d.execute("update sessions set active=? where id=?", (9999999999, sid))
    r = c.post(f"/api/v1/sessions/{sid}/continue")
    assert r.status_code == 409
