"""#20 phase 2 : quotas persistants et erreurs expurgées journalisées.

Tests simulés sans réseau : request() est mocké pour simuler succès,
timeout, 429, provider injoignable et réponse malformée. Vérifie les codes
d'erreur stables, l'absence de str(exc)/secret dans les logs, le backoff
borné et l'application du quota journalier persisté dans runtime.
"""

import json

import httpx
import pytest

from ambient import access, api, core, providers, store
from ambient.config import Settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, capfd):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()
    capfd.readouterr()


def make_client():
    from fastapi.testclient import TestClient

    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def configure_provider(quota_per_day: int = 0):
    api.configure(
        Settings(
            allow_summary=True,
            providers=[
                {
                    "name": "alpha",
                    "url": "https://provider.example.org/v1",
                    "summary_model": "m1",
                    "quota_per_day": quota_per_day,
                }
            ],
            usage_provider={"summary": "alpha"},
        )
    )


def make_session_with_body(title: str) -> int:
    with store.db(True) as d:
        sid = core.create(d, title)
        core.change(
            d, sid, core.Edit(oid=f"init-{title}", base=0, pos=0, before="", insert="texte de test")
        )
        return sid


def read_log_events(capfd) -> list[dict]:
    raw = capfd.readouterr().err
    return [json.loads(line) for line in raw.splitlines() if line.strip().startswith("{")]


def test_quota_limits_daily_calls(monkeypatch, capfd):
    """Quota de 2 appels/jour : les 2 premiers passent, le 3e est bloqué."""
    configure_provider(quota_per_day=2)
    monkeypatch.setattr(providers, "request", lambda *a: "résumé simulé")
    for i in range(3):
        make_session_with_body(f"session-{i}")
        capfd.readouterr()
        providers.step()
    events = read_log_events(capfd)
    quota_events = [e for e in events if e["event"] == "PROVIDER.QUOTA_EXCEEDED"]
    assert len(quota_events) == 1
    assert quota_events[0]["error_code"] == "PROVIDER.QUOTA_EXCEEDED"
    # Seuls 2 documents ont été produits
    with store.db() as d:
        count = d.execute(
            "select count(*) from documents where kind='summary'"
        ).fetchone()[0]
        assert count == 2
    # Le quota est persisté dans runtime
    with store.db() as d:
        rows = d.execute(
            "select value from runtime where key like 'provider-quota:%'"
        ).fetchall()
        assert sum(int(r[0]) for r in rows) == 2


def test_quota_zero_means_unlimited(monkeypatch, capfd):
    """quota_per_day=0 : aucun blocage, tous les appels passent."""
    configure_provider(quota_per_day=0)
    monkeypatch.setattr(providers, "request", lambda *a: "résumé simulé")
    for i in range(5):
        make_session_with_body(f"session-{i}")
        capfd.readouterr()
        providers.step()
    events = read_log_events(capfd)
    assert not [e for e in events if e["event"] == "PROVIDER.QUOTA_EXCEEDED"]
    with store.db() as d:
        count = d.execute(
            "select count(*) from documents where kind='summary'"
        ).fetchone()[0]
        assert count == 5


@pytest.mark.parametrize(
    "exc,code",
    [
        (httpx.TimeoutException("timeout secret-url"), "PROVIDER.TIMEOUT"),
        (httpx.ConnectError("connect failed"), "PROVIDER.UNREACHABLE"),
        (
            httpx.HTTPStatusError(
                "429",
                request=httpx.Request("POST", "https://provider.example.org/v1/x"),
                response=httpx.Response(429),
            ),
            "PROVIDER.RATE_LIMITED",
        ),
        (ValueError("réponse malformée avec SECRET"), "PROVIDER.MALFORMED"),
    ],
)
def test_errors_are_logged_expurged(monkeypatch, capfd, exc, code):
    """Chaque panne simulée produit un code stable expurgé, sans str(exc)."""
    configure_provider()

    def failing_request(*a):
        raise exc

    monkeypatch.setattr(providers, "request", failing_request)
    make_session_with_body("session-erreur")
    capfd.readouterr()
    providers.step()
    raw = capfd.readouterr().err
    events = [json.loads(line) for line in raw.splitlines() if line.strip().startswith("{")]
    errors = [e for e in events if e["event"] == "PROVIDER.ERROR"]
    assert len(errors) == 1
    assert errors[0]["error_code"] == code
    # Le message brut de l'exception et les secrets n'apparaissent pas
    assert "SECRET" not in raw
    assert "secret-url" not in raw
    assert "timeout secret" not in raw
    # Pas d'URL complète dans les ids (hashé)
    assert "provider.example.org" not in raw


def test_backoff_is_bounded_after_error(monkeypatch, capfd):
    """Après une erreur, la requête est replanifiée avec un backoff borné."""
    configure_provider()
    monkeypatch.setattr(
        providers, "request", lambda *a: (_ for _ in ()).throw(httpx.TimeoutException("t"))
    )
    sid = make_session_with_body("session-backoff")
    capfd.readouterr()
    providers.step()
    with store.db() as d:
        row = d.execute(
            "select tries,due from requests where sid=?", (sid,)
        ).fetchone()
        assert row["tries"] == 1
        import time

        assert row["due"] > time.time()  # replanifié dans le futur
        assert row["due"] <= time.time() + 120  # backoff borné (60 * tries)
