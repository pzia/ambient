"""#152 : modifications atomiques des pièces jointes sous concurrence.

Deux threads parts en même temps (barrière) : suppressions simultanées et
ajout/suppression simultanés. Chaque modification confirmée doit rester
effective après join, sans perte due à une lecture/écriture séparées.
"""

import json
import threading

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def make_client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def seed(client, names):
    """Injecte directement des pièces jointes factices dans le runtime."""
    items = [
        {
            "id": name,
            "filename": name + ".txt",
            "format": "text",
            "sha256": name * 64,
            "size": 10,
            "text": "contenu " + name,
            "created_at": 0.0,
        }
        for name in names
    ]
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values(?,?)",
            ("attachments", json.dumps(items)),
        )


def ids(client):
    return sorted(a["id"] for a in client.get("/api/v1/attachments").json())


def test_concurrent_deletes_both_take_effect():
    client = make_client()
    """Deux suppressions simultanées : les deux pièces disparaissent."""
    seed(client, ["a", "b"])
    barrier = threading.Barrier(2)
    results = {}

    def delete(name):
        barrier.wait()
        results[name] = client.delete(f"/api/v1/attachments/{name}")

    threads = [threading.Thread(target=delete, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results["a"].status_code == 200
    assert results["b"].status_code == 200
    assert ids(client) == []


def test_concurrent_add_and_delete_no_lost_update():
    client = make_client()
    """Ajout et suppression simultanés : les deux sont effectifs."""
    seed(client, ["a"])
    barrier = threading.Barrier(2)
    results = {}

    def delete():
        barrier.wait()
        results["delete"] = client.delete("/api/v1/attachments/a")

    def add():
        barrier.wait()
        results["add"] = client.post(
            "/api/v1/attachments",
            files={"file": ("b.txt", b"contenu b", "text/plain")},
        )

    threads = [
        threading.Thread(target=delete),
        threading.Thread(target=add),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results["delete"].status_code == 200
    assert results["add"].status_code == 200
    remaining = ids(client)
    assert "a" not in remaining
    assert len(remaining) == 1  # la nouvelle pièce b (id dérivé du sha256)


def test_concurrent_double_delete_one_conflict():
    client = make_client()
    """Deux suppressions de la MÊME pièce : une réussit, l'autre 404."""
    seed(client, ["a"])
    barrier = threading.Barrier(2)
    results = []

    def delete():
        barrier.wait()
        results.append(client.delete("/api/v1/attachments/a"))

    threads = [threading.Thread(target=delete) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 404]
    assert ids(client) == []


def test_existing_attachments_preserved():
    client = make_client()
    """Les pièces existantes sont préservées lors d'un ajout."""
    seed(client, ["a", "b"])
    response = client.post(
        "/api/v1/attachments",
        files={"file": ("c.txt", b"contenu c", "text/plain")},
    )
    assert response.status_code == 200
    remaining = ids(client)
    assert "a" in remaining and "b" in remaining
    assert len(remaining) == 3
