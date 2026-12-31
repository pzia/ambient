"""Tests du schéma d'erreur REST uniforme et typé (#96)."""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()


def client(**headers):
    base = {"Authorization": "Bearer " + access.token()}
    base.update(headers)
    return TestClient(api.app, base_url=api.URL, headers=base)


def test_forbidden_error_schema():
    r = client().get("/api/v1/sessions", headers={"Origin": "http://example.org"})
    assert r.status_code == 403
    body = r.json()
    assert body["error"]["code"] == "FORBIDDEN"
    assert body["error"]["id"]


def test_unauthorized_error_schema():
    r = TestClient(api.app, base_url=api.URL).get(
        "/api/v1/sessions", headers={"Authorization": "Bearer bad"}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_not_found_error_schema():
    r = client().get("/api/v1/sessions/9999")
    assert r.status_code == 404
    body = r.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["id"]


def test_conflict_error_schema():
    c = client()
    p = "/api/v1/sessions"
    assert c.post(p).status_code == 200
    op = dict(oid="1", base=0, pos=0, before="", insert="x")
    assert c.post(p + "/1/operations", json=op).status_code == 200
    r = c.post(p + "/1/operations", json={**op, "oid": "2"})
    assert r.status_code == 409
    body = r.json()
    assert body["error"]["code"] == "CONFLICT"
    assert body["error"]["message"]


def test_validation_error_schema():
    r = client().post("/api/v1/sessions/1/operations", json={"oid": 123})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_openapi_documents_typed_errors():
    spec = api.app.openapi()
    schemas = spec["components"]["schemas"]
    assert "ErrorResponse" in schemas
    assert "ErrorDetail" in schemas
    detail = schemas["ErrorDetail"]
    assert set(detail["required"]) == {"code", "message"}
    for path_item in spec["paths"].values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            responses = operation.get("responses", {})
            for code in ("401", "403", "404", "409", "422", "500"):
                assert code in responses, f"code {code} manquant"
                schema = responses[code]["content"]["application/json"]["schema"]
                assert schema["$ref"] == "#/components/schemas/ErrorResponse"
