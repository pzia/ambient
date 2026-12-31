"""#20 phase 1 : registre de providers nommés, affectation par usage et
consentement explicite par défaut désactivé.

Tests simulés, sans appel réseau : la résolution et le consentement sont
testés directement, les services métier sont branchés sur le registre avec
repli de compatibilité sur l'ancien provider unique.
"""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, providers, store
from ambient.config import Settings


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


def make_settings(**kwargs) -> Settings:
    return Settings(**kwargs)


def test_registry_defaults_are_empty_and_opt_in():
    """Aucun provider configuré par défaut ; consentement désactivé."""
    c = make_settings()
    assert c.providers == []
    assert c.usage_provider == {}
    assert not c.allow_summary
    assert not c.allow_stt
    assert not c.allow_documents
    assert not c.allow_diagnostic
    for usage in providers.REMOTE_USAGES:
        assert not providers.allowed(c, usage)


def test_registry_named_providers_roundtrip():
    """Les providers nommés sont persistés via l'API settings."""
    c = client()
    config = {
        "providers": [
            {
                "name": "alpha",
                "url": "https://alpha.example.org/v1/",
                "summary_model": "m1",
            },
            {
                "name": "beta",
                "url": "http://127.0.0.1:8099/v1",
                "stt_model": "m2",
                "enabled": False,
            },
        ]
    }
    response = c.put("/api/v1/settings", json=config)
    assert response.status_code == 200
    stored = c.get("/api/v1/settings").json()
    names = [p["name"] for p in stored["providers"]]
    assert names == ["alpha", "beta"]
    # L'URL est normalisée en /v1
    assert stored["providers"][0]["url"].endswith("/v1")
    # Les secrets ne sont jamais dans les settings
    assert "api_key" not in str(stored)
    assert "secret" not in str(stored).lower()


def test_provider_entry_rejects_invalid_url():
    """URL avec identifiants ou scheme non HTTPS non loopback refusée."""
    from ambient.config import ProviderEntry

    with pytest.raises(ValueError):
        ProviderEntry(name="x", url="https://user:pass@example.org/v1")
    with pytest.raises(ValueError):
        ProviderEntry(name="x", url="http://example.org/v1")
    # Loopback HTTP accepté
    entry = ProviderEntry(name="x", url="http://localhost:8099/v1")
    assert entry.url.endswith("/v1")


def test_resolve_usage_from_registry():
    """L'affectation par usage résout le provider nommé du registre."""
    c = make_settings(
        providers=[
            {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"},
            {"name": "beta", "url": "https://b.example.org/v1", "stt_model": "m2"},
        ],
        usage_provider={"summary": "alpha", "stt": "beta"},
    )
    entry, model = providers.resolve_usage(c, "summary")
    assert entry.name == "alpha"
    assert model == "m1"
    entry, model = providers.resolve_usage(c, "stt")
    assert entry.name == "beta"
    assert model == "m2"


def test_resolve_usage_disabled_entry_returns_none():
    """Un provider désactivé dans le registre ne résout rien."""
    c = make_settings(
        providers=[
            {"name": "alpha", "url": "https://a.example.org/v1", "enabled": False}
        ],
        usage_provider={"summary": "alpha"},
    )
    entry, model = providers.resolve_usage(c, "summary")
    assert entry is None and model is None


def test_resolve_usage_fallback_legacy_unique_provider():
    """Sans registre, l'ancien provider unique reste utilisé (compat)."""
    c = make_settings(
        provider="https://legacy.example.org/v1",
        summary_model="legacy-m",
        stt_model="legacy-s",
    )
    entry, model = providers.resolve_usage(c, "summary")
    assert entry is not None and entry.url.endswith("/v1")
    assert model == "legacy-m"
    entry, model = providers.resolve_usage(c, "stt")
    assert model == "legacy-s"


def test_consent_per_usage_default_off():
    """Chaque usage distant exige un consentement explicite."""
    c = make_settings()
    assert not providers.allowed(c, "summary")
    assert not providers.allowed(c, "stt")
    assert not providers.allowed(c, "documents")
    assert not providers.allowed(c, "diagnostic")
    # Consentement summary activé avec un provider valide du registre
    c = make_settings(
        allow_summary=True,
        allow_documents=True,
        providers=[
            {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m1"}
        ],
        usage_provider={"summary": "alpha"},
    )
    assert providers.allowed(c, "summary")
    assert providers.allowed(c, "documents")
    assert not providers.allowed(c, "stt")
    assert not providers.allowed(c, "diagnostic")


def test_enqueue_requires_consent_and_resolved_provider():
    """enqueue refuse sans consentement ou sans provider résolu."""
    from ambient import core

    with store.db(True) as d:
        sid = core.create(d, "Session")
        core.change(
            d,
            sid,
            core.Edit(oid="init-1", base=0, pos=0, before="", insert="Bonjour"),
        )
    # Aucun consentement, aucun provider
    api.configure(make_settings())
    with store.db(True) as d:
        with pytest.raises(PermissionError):
            providers.enqueue(d, sid)
    # Consentement + provider du registre DÉSACTIVÉ : resolve_usage
    # retourne None, enqueue refuse (#20).
    api.configure(
        make_settings(
            allow_summary=True,
            providers=[
                {
                    "name": "alpha",
                    "url": "https://a.example.org/v1",
                    "summary_model": "m1",
                    "enabled": False,
                }
            ],
            usage_provider={"summary": "alpha"},
        )
    )
    with store.db(True) as d:
        with pytest.raises(PermissionError):
            providers.enqueue(d, sid)
    # Consentement + provider actif : enfile avec l'URL et le model résolus
    api.configure(
        make_settings(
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
    with store.db(True) as d:
        providers.enqueue(d, sid)
        row = d.execute("select provider,model from requests where sid=?", (sid,)).fetchone()
        assert row["provider"].endswith("/v1")
        assert row["model"] == "m1"
