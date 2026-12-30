"""Local credentials. Only the CLI and REST adapter read the installation secret."""

import hmac
import re
import secrets

from .store import root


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


def authorize(method: str, resource: str, header: str) -> int:
    if not header.isascii():
        return 401
    if secrets.compare_digest(header, "Bearer " + token()):
        return 200
    if not secrets.compare_digest(header, "Bearer " + reader_token()):
        return 401
    if method == "GET" and re.fullmatch(
        r"/(?:status|sessions(?:/[0-9]+(?:/raw|/documents)?)?)", resource
    ):
        return 200
    return 403
