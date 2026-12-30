"""Local credentials. Only the CLI and REST adapter read the installation secret.

Supporte la gestion de clients MCP individuels avec révocation.
Les clients sont stockés dans la table runtime (JSON) pour rester
compatibles avec le processus de mise à jour (user_version=1).
"""

import hashlib
import hmac
import json
import re
import secrets
import time

from .store import db, root

RUNTIME_KEY = "mcp_clients"


def token() -> str:
    value = (root() / "hot/token").read_text()
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("AUTH.INVALID_TOKEN")
    return value


def issue():
    path = root() / "hot/token"
    if not path.exists():
        with path.open("x") as f:
            f.write(secrets.token_hex(32))


def reader_token() -> str:
    return hmac.digest(bytes.fromhex(token()), b"ambient/mcp/read/v1", "sha256").hex()


# --- Gestion des clients MCP ---


def _hash_token(token_value: str) -> str:
    return hashlib.sha256(token_value.encode()).hexdigest()


def _load_clients() -> list[dict]:
    with db() as d:
        row = d.execute(
            "select value from runtime where key=?", (RUNTIME_KEY,)
        ).fetchone()
        if not row:
            return []
        return json.loads(row[0])


def _save_clients(clients: list[dict]):
    with db(True) as d:
        d.execute(
            "insert or replace into runtime values(?,?)",
            (RUNTIME_KEY, json.dumps(clients)),
        )


def register_client(name: str) -> tuple[str, str]:
    """Enregistre un nouveau client MCP. Retourne (client_id, token_en_clair)."""
    client_id = secrets.token_hex(8)
    token_value = secrets.token_hex(32)
    clients = _load_clients()
    clients.append(
        {
            "id": client_id,
            "name": name,
            "token_hash": _hash_token(token_value),
            "created_at": time.time(),
            "revoked_at": None,
            "last_used_at": None,
        }
    )
    _save_clients(clients)
    return client_id, token_value


def list_clients() -> list[dict]:
    """Liste les clients (sans les tokens)."""
    return [
        {k: v for k, v in c.items() if k != "token_hash"}
        for c in _load_clients()
    ]


def revoke_client(client_id: str) -> bool:
    """Révoque un client. Retourne True si trouvé et révoqué."""
    clients = _load_clients()
    for c in clients:
        if c["id"] == client_id and c["revoked_at"] is None:
            c["revoked_at"] = time.time()
            _save_clients(clients)
            return True
    return False


def find_client_by_token(token_value: str) -> dict | None:
    """Trouve un client actif par son token. Met à jour last_used_at."""
    token_hash = _hash_token(token_value)
    clients = _load_clients()
    for c in clients:
        if c["token_hash"] == token_hash and c["revoked_at"] is None:
            c["last_used_at"] = time.time()
            _save_clients(clients)
            return c
    return None


def authorize(method: str, resource: str, header: str) -> int:
    if not header.isascii():
        return 401
    # Token principal (accès complet)
    if secrets.compare_digest(header, "Bearer " + token()):
        return 200
    # Token reader legacy (lecture seule)
    if secrets.compare_digest(header, "Bearer " + reader_token()):
        if method == "GET" and re.fullmatch(
            r"/(?:status|sessions(?:/[0-9]+(?:/raw|/documents)?)?)", resource
        ):
            return 200
        return 403
    # Tokens clients MCP
    if header.startswith("Bearer "):
        client = find_client_by_token(header[7:])
        if client:
            if method == "GET" and re.fullmatch(
                r"/(?:status|sessions(?:/[0-9]+(?:/raw|/documents)?)?)", resource
            ):
                return 200
            return 403
    return 401
