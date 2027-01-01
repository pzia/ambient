"""#138 phase 1 : socle d'analyse LLM — patterns versionnés, provider de
confiance, aperçu borné des données transmises. Tests simulés sans réseau.
"""

import json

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
    # #31 : toute création est « proposed » et inactive, validation requise
    assert created["active"] is False
    assert created["status"] == "proposed"

    # Listing
    patterns = c.get("/api/v1/analysis/patterns").json()
    assert len(patterns) == 1
    assert patterns[0]["name"] == "résumé de réunion"

    # Récupération
    got = c.get(f"/api/v1/analysis/patterns/{created['id']}").json()
    assert got["id"] == created["id"]

    # Nouvelle version du même pattern (même id) : re-proposée, à re-valider
    response = c.post(
        "/api/v1/analysis/patterns",
        json=make_pattern(id=created["id"], instruction="Nouvelle consigne"),
    )
    assert response.status_code == 200
    assert response.json()["version"] == 2
    assert response.json()["status"] == "proposed"
    assert response.json()["active"] is False
    # La dernière version est celle listée
    patterns = c.get("/api/v1/analysis/patterns").json()
    assert len(patterns) == 1
    assert patterns[0]["version"] == 2


def test_pattern_activation():
    """#31 : validation humaine puis activation/désactivation d'un template."""
    c = client()
    created = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    # Activation refusée sans validation humaine
    response = c.put(
        f"/api/v1/analysis/patterns/{created['id']}/active", json={"active": True}
    )
    assert response.status_code == 409
    # Validation humaine explicite
    response = c.post(f"/api/v1/analysis/patterns/{created['id']}/validate")
    assert response.status_code == 200
    assert response.json()["status"] == "validated"
    assert response.json()["active"] is True
    # Désactivation / réactivation après validation
    response = c.put(
        f"/api/v1/analysis/patterns/{created['id']}/active", json={"active": False}
    )
    assert response.status_code == 200
    assert response.json()["active"] is False
    response = c.put(
        f"/api/v1/analysis/patterns/{created['id']}/active", json={"active": True}
    )
    assert response.json()["active"] is True
    # Rejet → inactif
    response = c.post(f"/api/v1/analysis/patterns/{created['id']}/reject")
    assert response.json()["status"] == "rejected"
    assert response.json()["active"] is False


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


def test_analysis_run_enqueue_and_process(monkeypatch):
    """#138 phase 2 : enqueue + traitement asynchrone avec résultat traçable."""
    from ambient import providers

    c = client()
    # Configure un provider avec consentement
    from ambient import api as api_mod
    from ambient.config import Settings

    api_mod.configure(
        Settings(
            allow_summary=True,
            providers=[
                {
                    "name": "alpha",
                    "url": "https://a.example.org/v1",
                    "summary_model": "m1",
                }
            ],
            usage_provider={"summary": "alpha"},
        )
    )
    pattern = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    c.post(f"/api/v1/analysis/patterns/{pattern['id']}/validate")  # #31 : validation humaine
    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d, sid, core.Edit(oid="init-1", base=0, pos=0, before="", insert="Bonjour le monde")
        )
    # Enqueue via l'API
    response = c.post(
        f"/api/v1/analysis/patterns/{pattern['id']}/run", json={"sid": sid}
    )
    assert response.status_code == 200
    assert response.json()["state"] == "pending"
    # Status avant traitement
    status = c.get(f"/api/v1/analysis/patterns/{pattern['id']}/runs/{sid}").json()
    assert status["state"] == "pending"
    # Traite avec un provider mocké (aucun réseau)
    monkeypatch.setattr(
        providers, "_analysis_completion", lambda *a: '{"resume": "bonjour"}'
    )
    providers.step_analysis(__import__("time").time())
    # Status après traitement
    status = c.get(f"/api/v1/analysis/patterns/{pattern['id']}/runs/{sid}").json()
    assert status["state"] == "completed"
    # Le résultat est traçable (snapshot, pattern, provider, model)
    with store.db() as d:
        row = d.execute(
            "select value from documents where sid=? and kind='analysis'", (sid,)
        ).fetchone()
        result = json.loads(row[0])
        assert result["status"] == "proposed"
        assert result["pattern_id"] == pattern["id"]
        assert result["provider"].endswith("/v1")
        assert result["model"] == "m1"
        assert result["input_sha256"]
        assert result["result"] == '{"resume": "bonjour"}'


def test_analysis_run_requires_consent():
    """#138 : sans consentement explicite, l'enqueue est refusé (403)."""
    c = client()
    pattern = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    c.post(f"/api/v1/analysis/patterns/{pattern['id']}/validate")  # #31 : validation humaine
    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d, sid, core.Edit(oid="init-1", base=0, pos=0, before="", insert="texte")
        )
    # Aucun consentement configuré (défaut)
    response = c.post(
        f"/api/v1/analysis/patterns/{pattern['id']}/run", json={"sid": sid}
    )
    assert response.status_code in (403, 409)


def test_analysis_cancel_pending(monkeypatch):
    """#138 phase 2 : annulation d'un job en attente."""
    from ambient import api as api_mod
    from ambient.config import Settings

    c = client()
    api_mod.configure(
        Settings(
            allow_summary=True,
            providers=[
                {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}
            ],
            usage_provider={"summary": "alpha"},
        )
    )
    pattern = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    c.post(f"/api/v1/analysis/patterns/{pattern['id']}/validate")  # #31 : validation humaine
    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d, sid, core.Edit(oid="init-1", base=0, pos=0, before="", insert="texte")
        )
    c.post(f"/api/v1/analysis/patterns/{pattern['id']}/run", json={"sid": sid})
    # Annule avant traitement
    response = c.post(f"/api/v1/analysis/patterns/{pattern['id']}/runs/{sid}/cancel")
    assert response.status_code == 200
    assert response.json() is True
    status = c.get(f"/api/v1/analysis/patterns/{pattern['id']}/runs/{sid}").json()
    assert status["state"] == "absent"


def test_analysis_stale_result_rejected(monkeypatch):
    """#138 phase 2 : un résultat obsolète (session modifiée entre
    l'enqueue et l'exécution) est rejeté sans être stocké."""
    from ambient import api as api_mod
    from ambient import providers
    from ambient.config import Settings

    c = client()
    api_mod.configure(
        Settings(
            allow_summary=True,
            providers=[
                {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}
            ],
            usage_provider={"summary": "alpha"},
        )
    )
    pattern = c.post("/api/v1/analysis/patterns", json=make_pattern()).json()
    c.post(f"/api/v1/analysis/patterns/{pattern['id']}/validate")  # #31 : validation humaine
    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d, sid, core.Edit(oid="init-1", base=0, pos=0, before="", insert="texte initial")
        )
    c.post(f"/api/v1/analysis/patterns/{pattern['id']}/run", json={"sid": sid})
    # Modifie la session AVANT le traitement → rev change → résultat obsolète
    with store.db(True) as d:
        core.change(
            d,
            sid,
            core.Edit(oid="edit-2", base=1, pos=0, before="", insert="MODIFIÉ "),
        )
    monkeypatch.setattr(providers, "_analysis_completion", lambda *a: "résultat")
    providers.step_analysis(__import__("time").time())
    with store.db() as d:
        # Aucun document d'analyse stocké
        row = d.execute(
            "select value from documents where sid=? and kind='analysis'", (sid,)
        ).fetchone()
        assert row is None
        # La requête obsolète a été supprimée
        assert not d.execute(
            "select 1 from requests where sid=? and kind='analysis'", (sid,)
        ).fetchone()
