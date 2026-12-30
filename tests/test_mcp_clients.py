"""Tests de la gestion des clients MCP (enregistrement, liste, révocation)."""


import pytest

from ambient import access, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def test_register_client():
    client_id, token = access.register_client("test-client")
    assert len(client_id) == 16  # 8 bytes hex
    assert len(token) == 64  # 32 bytes hex
    clients = access.list_clients()
    assert len(clients) == 1
    assert clients[0]["id"] == client_id
    assert clients[0]["name"] == "test-client"
    assert clients[0]["revoked_at"] is None
    assert "token_hash" not in clients[0]  # Pas de hash exposé


def test_multiple_clients():
    id1, token1 = access.register_client("client1")
    id2, token2 = access.register_client("client2")
    assert id1 != id2
    assert token1 != token2
    clients = access.list_clients()
    assert len(clients) == 2


def test_find_client_by_token():
    client_id, token = access.register_client("test")
    client = access.find_client_by_token(token)
    assert client is not None
    assert client["id"] == client_id
    assert client["last_used_at"] is not None


def test_find_client_invalid_token():
    client = access.find_client_by_token("invalid_token")
    assert client is None


def test_revoke_client():
    client_id, token = access.register_client("test")
    assert access.revoke_client(client_id)
    clients = access.list_clients()
    assert clients[0]["revoked_at"] is not None
    # Le token révoqué ne doit plus être trouvé
    client = access.find_client_by_token(token)
    assert client is None


def test_revoke_nonexistent_client():
    assert not access.revoke_client("nonexistent")


def test_revoke_already_revoked():
    client_id, _ = access.register_client("test")
    assert access.revoke_client(client_id)
    assert not access.revoke_client(client_id)  # Déjà révoqué


def test_revoke_does_not_affect_others():
    id1, token1 = access.register_client("client1")
    id2, token2 = access.register_client("client2")
    access.revoke_client(id1)
    # client2 doit toujours être valide
    client = access.find_client_by_token(token2)
    assert client is not None
    assert client["id"] == id2
    # client1 doit être révoqué
    assert access.find_client_by_token(token1) is None


def test_authorize_with_client_token():
    _, token = access.register_client("test")
    # GET autorisé
    assert access.authorize("GET", "/status", f"Bearer {token}") == 200
    assert access.authorize("GET", "/sessions", f"Bearer {token}") == 200
    # POST refusé (lecture seule)
    assert access.authorize("POST", "/sessions", f"Bearer {token}") == 403
    # PUT refusé
    assert access.authorize("PUT", "/settings", f"Bearer {token}") == 403


def test_authorize_with_revoked_token():
    client_id, token = access.register_client("test")
    access.revoke_client(client_id)
    assert access.authorize("GET", "/status", f"Bearer {token}") == 401


def test_authorize_main_token_still_works():
    main_token = access.token()
    assert access.authorize("GET", "/status", f"Bearer {main_token}") == 200
    assert access.authorize("POST", "/sessions", f"Bearer {main_token}") == 200


def test_authorize_legacy_reader_token_still_works():
    reader = access.reader_token()
    assert access.authorize("GET", "/status", f"Bearer {reader}") == 200
    assert access.authorize("POST", "/sessions", f"Bearer {reader}") == 403


def test_clients_persist_across_calls():
    id1, _ = access.register_client("client1")
    id2, _ = access.register_client("client2")
    # Les clients persistent dans la DB
    clients = access.list_clients()
    assert len(clients) == 2
    ids = {c["id"] for c in clients}
    assert ids == {id1, id2}
