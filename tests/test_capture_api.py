"""Tests des endpoints REST Record/Live ciblés (indépendance stricte)."""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, store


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


def test_capture_record_endpoint():
    c = client()
    # État initial : record=False, live=True (défaut)
    settings = c.get("/api/v1/settings").json()
    assert settings["record"] is False
    assert settings["live"] is True

    # Activer Record sans toucher Live
    r = c.put("/api/v1/capture/record", json={"enabled": True})
    assert r.status_code == 200
    assert r.json() is True
    settings = c.get("/api/v1/settings").json()
    assert settings["record"] is True
    assert settings["live"] is True  # inchangé

    # Désactiver Record
    c.put("/api/v1/capture/record", json={"enabled": False})
    settings = c.get("/api/v1/settings").json()
    assert settings["record"] is False
    assert settings["live"] is True


def test_capture_live_endpoint():
    c = client()
    settings = c.get("/api/v1/settings").json()
    assert settings["record"] is False
    assert settings["live"] is True

    # Désactiver Live sans toucher Record
    r = c.put("/api/v1/capture/live", json={"enabled": False})
    assert r.status_code == 200
    assert r.json() is False
    settings = c.get("/api/v1/settings").json()
    assert settings["record"] is False  # inchangé
    assert settings["live"] is False

    # Réactiver Live
    c.put("/api/v1/capture/live", json={"enabled": True})
    settings = c.get("/api/v1/settings").json()
    assert settings["record"] is False
    assert settings["live"] is True


def test_four_combinations_via_endpoints():
    c = client()
    for record in (False, True):
        for live in (False, True):
            c.put("/api/v1/capture/record", json={"enabled": record})
            c.put("/api/v1/capture/live", json={"enabled": live})
            settings = c.get("/api/v1/settings").json()
            assert settings["record"] == record
            assert settings["live"] == live
            status = c.get("/api/v1/status").json()
            assert status["record"] == record
            assert status["live"] == live


def test_capture_endpoints_require_auth():
    c = TestClient(api.app, base_url=api.URL)
    # Sans token
    assert c.put("/api/v1/capture/record", json={"enabled": True}).status_code == 401
    # Avec token reader MCP (lecture seule)
    c.headers["Authorization"] = "Bearer " + access.reader_token()
    assert c.put("/api/v1/capture/record", json={"enabled": True}).status_code == 403
    assert c.put("/api/v1/capture/live", json={"enabled": False}).status_code == 403
    # Le reader peut lire le status
    assert c.get("/api/v1/status").status_code == 200


def test_capture_endpoints_validation():
    c = client()
    # corps invalide
    assert c.put("/api/v1/capture/record", json={}).status_code == 422
    assert c.put("/api/v1/capture/record", json={"enabled": "yes"}).status_code == 422
    assert c.put("/api/v1/capture/live", json={"enabled": 1}).status_code == 422
