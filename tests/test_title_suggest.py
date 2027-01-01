"""#187 : proposition de titre locale depuis le transcript (template).

La proposition est un calcul pur : aucune mutation du titre confirmé, aucun
appel distant. Transcript vide → None (indisponible explicite).
"""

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


@pytest.fixture
def client():
    return TestClient(
        api.app,
        base_url=api.URL,
        headers={"Authorization": "Bearer " + access.token()},
    )


def _create_session(body: str, title: str | None = None) -> int:
    with store.db(True) as d:
        sid = core.create(d, title)
        if body:
            core.change(
                d, sid, core.Edit(oid="1", base=0, pos=0, before="", insert=body)
            )
        return sid


def test_suggest_uses_first_non_empty_line(client):
    sid = _create_session("\n  Réunion weekly\ndeuxième ligne\n")
    r = client.get(f"/api/v1/sessions/{sid}/title/suggest")
    assert r.status_code == 200
    assert r.json() == {"id": sid, "title": "Réunion weekly"}


def test_suggest_does_not_modify_confirmed_title(client):
    sid = _create_session("Contenu du transcript", title="Titre manuel")
    r = client.get(f"/api/v1/sessions/{sid}/title/suggest")
    assert r.status_code == 200
    assert r.json()["title"] == "Contenu du transcript"
    with store.db() as d:
        row = d.execute("select title from sessions where id=?", (sid,)).fetchone()
        assert row["title"] == "Titre manuel"  # jamais écrasé par la proposition


def test_suggest_empty_transcript_is_unavailable(client):
    sid = _create_session("")
    r = client.get(f"/api/v1/sessions/{sid}/title/suggest")
    assert r.status_code == 200
    assert r.json() == {"id": sid, "title": None}


def test_suggest_truncates_to_max_title_chars(client):
    from ambient.core import MAX_TITLE_CHARS

    sid = _create_session("x" * (MAX_TITLE_CHARS + 50))
    r = client.get(f"/api/v1/sessions/{sid}/title/suggest")
    assert r.status_code == 200
    assert r.json()["title"] == "x" * MAX_TITLE_CHARS


def test_suggest_unknown_session_404(client):
    assert client.get("/api/v1/sessions/9999/title/suggest").status_code == 404
