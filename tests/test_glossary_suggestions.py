"""#94 phase 2 : suggestions de glossaire issues des corrections humaines.

Les suggestions proviennent des ops ``origin='human'`` qui remplacent un
fragment court par un autre. Elles sont soumise à validation humaine
explicite (accepté → ajout au glossaire, rejeté → plus jamais proposé) ;
aucune modification du texte canonique. État stocké dans ``runtime``.
"""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, glossary, store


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


def _corrected_session(before: str, insert: str) -> int:
    """Session avec une correction humaine before → insert."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d, sid, core.Edit(oid="1", base=0, pos=0, before="", insert=before)
        )
        core.change(
            d,
            sid,
            core.Edit(oid="2", base=1, pos=0, before=before, insert=insert),
        )
        return sid


def test_suggestion_from_human_correction(client):
    _corrected_session("Ott", "Over-the-top")
    r = client.get("/api/v1/glossary/suggestions")
    assert r.status_code == 200
    suggestions = r.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["term"] == "Ott"
    assert suggestions[0]["replacement"] == "Over-the-top"


def test_accept_adds_to_glossary_and_clears_suggestion(client):
    _corrected_session("Ott", "Over-the-top")
    seq = client.get("/api/v1/glossary/suggestions").json()["suggestions"][0][
        "seq"
    ]
    r = client.post(f"/api/v1/glossary/suggestions/{seq}/accept")
    assert r.status_code == 200
    assert r.json()["term"] == "Ott"
    assert r.json()["replacement"] == "Over-the-top"
    # Le terme est maintenant au glossaire
    entries = client.get("/api/v1/glossary").json()["entries"]
    assert [e["term"] for e in entries] == ["Ott"]
    # La suggestion est traitée : plus proposée
    assert client.get("/api/v1/glossary/suggestions").json() == {
        "suggestions": []
    }
    # Une deuxième acceptation est impossible
    assert (
        client.post(f"/api/v1/glossary/suggestions/{seq}/accept").status_code
        == 404
    )


def test_reject_clears_suggestion_without_glossary_change(client):
    _corrected_session("Ott", "Over-the-top")
    seq = client.get("/api/v1/glossary/suggestions").json()["suggestions"][0][
        "seq"
    ]
    assert client.post(f"/api/v1/glossary/suggestions/{seq}/reject").json() is True
    assert client.get("/api/v1/glossary").json() == {"entries": []}
    assert client.get("/api/v1/glossary/suggestions").json() == {
        "suggestions": []
    }
    assert (
        client.post(f"/api/v1/glossary/suggestions/{seq}/reject").status_code
        == 404
    )


def test_no_suggestion_for_insert_or_delete_or_known_term(client):
    with store.db(True) as d:
        sid = core.create(d)
        # Insertion pure (before vide) : pas une correction
        core.change(
            d, sid, core.Edit(oid="1", base=0, pos=0, before="", insert="Bonjour")
        )
        # Suppression pure (insert vide) : pas une correction
        core.change(
            d, sid, core.Edit(oid="2", base=1, pos=0, before="Bonjour", insert="")
        )
        # Correction dont le terme est déjà au glossaire
        glossary.add_entry(d, "Ott", "Over-the-top")
        core.change(
            d,
            sid,
            core.Edit(oid="3", base=2, pos=0, before="", insert="Ott là"),
        )
        core.change(
            d, sid, core.Edit(oid="4", base=3, pos=0, before="Ott", insert="OTT")
        )
    assert client.get("/api/v1/glossary/suggestions").json() == {
        "suggestions": []
    }


def test_unknown_suggestion_404(client):
    assert (
        client.post("/api/v1/glossary/suggestions/9999/accept").status_code == 404
    )
    assert (
        client.post("/api/v1/glossary/suggestions/9999/reject").status_code == 404
    )
