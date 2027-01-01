"""#138 phase 1 : socle d'analyse LLM — patterns versionnés, provider de
confiance, aperçu borné des données transmises. Tests simulés sans réseau.
"""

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


def make_pattern(**kwargs) -> dict:
    base = {
        "name": "résumé de réunion",
        "instruction": "Résume ce verbatim en français.",
        "output_structure": "json",
        "max_source_chars": 1000,
        "temperature": 0.2,
        "max_tokens": 500,
    }
    base.update(kwargs)
    return base


def test_pattern_crud_and_versioning():
    """Création, listing, récupération et versionnement des patterns."""
    c = client()
    response = c.post("/api/v1/analysis/patterns", json=make_pattern())
    assert response.status_code == 200
    created = response.json()
    assert created["version"] == 1
    assert created["active"] is True

    # Listing
    patterns = c.get("/api/v1/analysis/patterns").json()
    assert len(patterns) == 1
    assert patterns[0]["name"] == "résumé de réunion"

    # Récupération
    got = c.get(f"/api/v1/analysis/patterns/{created['id']}").json()
    assert got["id"] == created["id"]

    # Nouvelle version du même pattern (même id)
    response = c.post(
        "/api/v1/analysis/patterns",
        json=make_pattern(id=created["id"], instruction="Nouvelle consigne"),
    )
    assert response.status_code == 200
    assert response.json()["version"] == 2
    # La dernière version est celle listée
    patterns = c.get("/api/v1/analysis/patterns").json()
    assert len(patterns) == 1
    assert patterns[0]["version"] == 2


def test_pattern_activation():
    """Activation/désactivation d'un pattern."""
    c = client()
    created = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    response = c.put(f"/api/v1/analysis/patterns/{created['id']}/active", json={"active": False})
    assert response.status_code == 200
    assert response.json()["active"] is False
    response = c.put(f"/api/v1/analysis/patterns/{created['id']}/active", json={"active": True})
    assert response.json()["active"] is True


def test_pattern_not_found():
    c = client()
    assert c.get("/api/v1/analysis/patterns/inexistant").status_code == 404
    assert c.put("/api/v1/analysis/patterns/inexistant/active", json={"active": True}).status_code == 404


def test_preview_is_bounded_and_no_network():
    """L'aperçu est borné par max_source_chars et ne fait aucun appel."""
    c = client()
    created = c.post(
        "/api/v1/analysis/patterns", json=make_pattern(max_source_chars=1000)
    ).json()
    with store.db(True) as d:
        sid = core.create(d, "Session longue")
        long_text = "mot " * 2000  # > 1000 caractères
        core.change(
            d, sid, core.Edit(oid="init-1", base=0, pos=0, before="", insert=long_text)
        )
    response = c.post(
        f"/api/v1/analysis/patterns/{created['id']}/preview", json={"sid": sid}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["truncated"] is True
    assert payload["source_chars"] == 1000
    assert payload["pattern_version"] == 1
    # Le transcript est en message user (donnée), la consigne en system
    assert payload["messages"][0]["role"] == "system"
    assert payload["messages"][1]["role"] == "user"
    assert payload["messages"][1]["content"] == long_text[:1000]


def test_preview_selection_bounded():
    """La sélection de blocs borne le périmètre transmis."""
    c = client()
    created = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d, sid, core.Edit(oid="init-1", base=0, pos=0, before="", insert="ligne0\nligne1\nligne2")
        )
    response = c.post(
        f"/api/v1/analysis/patterns/{created['id']}/preview",
        json={"sid": sid, "selection": [0, 2]},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["messages"][1]["content"] == "ligne0\nligne2"


def test_trusted_provider_does_not_imply_consent():
    """#138 : le statut « de confiance » ne vaut pas consentement implicite."""
    from ambient import providers
    from ambient.config import Settings

    c = Settings(
        providers=[
            {
                "name": "alpha",
                "url": "https://a.example.org/v1",
                "summary_model": "m",
                "trusted": True,
            }
        ],
        usage_provider={"summary": "alpha"},
        # allow_summary reste False : pas de consentement implicite
    )
    assert c.providers[0].trusted is True
    assert not providers.allowed(c, "summary")
