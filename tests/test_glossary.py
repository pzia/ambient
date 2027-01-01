"""#94 phase 1 : glossaire local de terminologie et de corrections.

Stockage dans la table ``runtime`` (aucun changement de schéma). Le glossaire
reste local et réversible ; les entrées sont tracées sans contenu sensible
dans les journaux (ids uniquement).
"""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, glossary, store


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


def test_glossary_crud_rest(client):
    assert client.get("/api/v1/glossary").json() == {"entries": []}
    r = client.post(
        "/api/v1/glossary", json={"term": "  OTT  ", "replacement": " over-the-top "}
    )
    assert r.status_code == 200
    entry = r.json()
    assert entry["term"] == "OTT"  # strip appliqué
    assert entry["replacement"] == "over-the-top"
    assert entry["provenance"] == "human"
    entry_id = entry["id"]
    # Liste persistée
    entries = client.get("/api/v1/glossary").json()["entries"]
    assert [e["term"] for e in entries] == ["OTT"]
    # Modification
    r = client.put(
        f"/api/v1/glossary/{entry_id}",
        json={"term": "OTT", "replacement": "outre-cuidity"},
    )
    assert r.status_code == 200
    assert r.json()["replacement"] == "outre-cuidity"
    # Suppression
    assert client.delete(f"/api/v1/glossary/{entry_id}").json() is True
    assert client.get("/api/v1/glossary").json() == {"entries": []}
    # Entrées inconnues → 404
    assert client.put(
        "/api/v1/glossary/999", json={"term": "x", "replacement": "y"}
    ).status_code == 404
    assert client.delete("/api/v1/glossary/999").status_code == 404


def test_glossary_validation(client):
    assert client.post("/api/v1/glossary", json={"term": "   "}).status_code == 422
    assert (
        client.post(
            "/api/v1/glossary", json={"term": "x" * (glossary.MAX_TERM_CHARS + 1)}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/glossary",
            json={
                "term": "ok",
                "replacement": "y" * (glossary.MAX_REPLACEMENT_CHARS + 1),
            },
        ).status_code
        == 422
    )
    # Bornes exactes acceptées
    assert (
        client.post(
            "/api/v1/glossary",
            json={"term": "t" * glossary.MAX_TERM_CHARS},
        ).status_code
        == 200
    )


def test_glossary_unicode_and_accents(client):
    # Tests Unicode, accents, acronymes et français (#94)
    r = client.post(
        "/api/v1/glossary",
        json={"term": "Caféafé 🐦", "replacement": "café avec accent"},
    )
    assert r.status_code == 200
    assert r.json()["term"] == "Caféafé 🐦"
    entries = client.get("/api/v1/glossary").json()["entries"]
    assert entries[0]["term"] == "Caféafé 🐦"


def test_glossary_storage_is_runtime_no_schema_change():
    with store.db(True) as d:
        glossary.add_entry(d, " Nano ", " Cohere Nano ")
        row = d.execute(
            "select value from runtime where key='glossary'"
        ).fetchone()
        assert row is not None
        # user_version inchangé : aucun changement de schéma (#94 phase 1)
        version = d.execute("pragma user_version").fetchone()[0]
        assert version == store.SCHEMA_VERSION
