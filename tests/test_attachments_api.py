"""Tests API des endpoints de pièces jointes."""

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


def test_upload_txt():
    c = client()
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("test.txt", b"Hello attachment", "text/plain")},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["format"] == "text"
    assert data["filename"] == "test.txt"
    assert "text" not in data  # Le texte n'est pas dans la liste


def test_upload_and_get():
    c = client()
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("test.txt", b"Hello attachment", "text/plain")},
    )
    aid = r.json()["id"]
    r = c.get(f"/api/v1/attachments/{aid}")
    assert r.status_code == 200
    data = r.json()
    assert data["text"] == "Hello attachment"


def test_list_attachments():
    c = client()
    c.post(
        "/api/v1/attachments",
        files={"file": ("a.txt", b"A", "text/plain")},
    )
    c.post(
        "/api/v1/attachments",
        files={"file": ("b.txt", b"B", "text/plain")},
    )
    r = c.get("/api/v1/attachments")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 2
    assert all("text" not in item for item in data)


def test_delete_attachment():
    c = client()
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("test.txt", b"Hello", "text/plain")},
    )
    aid = r.json()["id"]
    r = c.delete(f"/api/v1/attachments/{aid}")
    assert r.status_code == 200
    assert r.json() is True
    # Ne doit plus exister
    r = c.get(f"/api/v1/attachments/{aid}")
    assert r.status_code == 404


def test_delete_nonexistent():
    c = client()
    r = c.delete("/api/v1/attachments/nonexistent")
    assert r.status_code == 404


def test_upload_unsupported_format():
    c = client()
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("test.xyz", b"\x00\x01\x02", "application/octet-stream")},
    )
    assert r.status_code == 415


def test_upload_too_large():
    c = client()
    from ambient import attachments as att

    big_content = b"x" * (att.MAX_FILE_SIZE + 1)
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("big.txt", big_content, "text/plain")},
    )
    assert r.status_code == 413


def test_upload_malformed():
    c = client()
    # DOCX invalide (pas un zip)
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("test.docx", b"not a zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r.status_code == 422


def test_attachments_require_auth():
    c = TestClient(api.app, base_url=api.URL)
    r = c.post(
        "/api/v1/attachments",
        files={"file": ("test.txt", b"Hello", "text/plain")},
    )
    assert r.status_code == 401


def test_reader_token_cannot_access_attachments():
    c = TestClient(api.app, base_url=api.URL)
    c.headers["Authorization"] = "Bearer " + access.reader_token()
    r = c.get("/api/v1/attachments")
    assert r.status_code == 403
