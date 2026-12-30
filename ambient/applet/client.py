"""Client API locale pour l'applet. Utilise la même API REST que l'UI et la CLI."""

from typing import Literal

import httpx

from .. import access
from ..api import URL


class AppletError(Exception):
    pass


class Timeout(AppletError):
    pass


class Unreachable(AppletError):
    pass


class Refused(AppletError):
    pass


def load_token() -> str:
    """Lit le jeton local (même utilisateur, fichiers 0600)."""
    return access.token()


class AmbientClient:
    def __init__(self, base_url: str = URL, token: str | None = None, timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.token = token if token is not None else load_token()
        self.timeout = timeout

    def _headers(self) -> dict:
        return {"Authorization": "Bearer " + self.token}

    def get_status(self) -> dict:
        """GET /api/v1/status. Lève Timeout, Unreachable ou Refused."""
        try:
            with httpx.Client(timeout=self.timeout) as c:
                r = c.get(self.base_url + "/api/v1/status", headers=self._headers())
        except httpx.TimeoutException:
            raise Timeout("timeout") from None
        except (httpx.ConnectError, httpx.NetworkError, OSError):
            raise Unreachable("injoignable") from None
        if r.status_code == 401:
            raise Refused("non autorisé")
        if r.status_code == 403:
            raise Refused("interdit")
        if r.status_code != 200:
            raise AppletError(f"HTTP {r.status_code}")
        return r.json()

    def set_record(self, enabled: bool) -> bool:
        """PUT /api/v1/capture/record. Ne modifie pas Live."""
        return self._put_toggle("record", enabled)

    def set_live(self, enabled: bool) -> bool:
        """PUT /api/v1/capture/live. Ne modifie pas Record."""
        return self._put_toggle("live", enabled)

    def _put_toggle(self, kind: Literal["record", "live"], enabled: bool) -> bool:
        try:
            with httpx.Client(timeout=self.timeout) as c:
                r = c.put(
                    f"{self.base_url}/api/v1/capture/{kind}",
                    headers=self._headers(),
                    json={"enabled": enabled},
                )
        except httpx.TimeoutException:
            raise Timeout("timeout") from None
        except (httpx.ConnectError, httpx.NetworkError, OSError):
            raise Unreachable("injoignable") from None
        if r.status_code in (401, 403):
            raise Refused("non autorisé")
        if r.status_code != 200:
            raise AppletError(f"HTTP {r.status_code}")
        return bool(r.json())

    def open_url(self) -> str:
        """URL de l'interface principale avec jeton dans le fragment."""
        return f"{self.base_url}/#{self.token}"
