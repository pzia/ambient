"""#115 phase 1 : état ouvert/fermé et unicité transactionnelle de la cible
d'acquisition (stocké dans runtime, aucun changement de schéma)."""

import time

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, live, store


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


def make_session(d, title="Session", active=None):
    return core.create(d, title, active=active)


def test_open_target_unicity_double_continuation():
    """Ouvrir A puis B : unicité — B est l'unique cible ouverte."""
    with store.db(True) as d:
        a = make_session(d, "A")
        b = make_session(d, "B")
        core.open_target(d, a)
        assert core.is_open(d, a) and not core.is_open(d, b)
        core.open_target(d, b)  # double continuation : bascule atomique
        assert core.is_open(d, b)
        assert not core.is_open(d, a)
        target = core.current_target(d)
        assert target["sid"] == b
        # La frontière audio est la rev courante de la cible
        assert target["rev"] == core.session(d, b)["rev"]


def test_close_target_and_close_other_noop():
    with store.db(True) as d:
        a = make_session(d, "A")
        b = make_session(d, "B")
        core.open_target(d, a)
        assert core.close_target(d, b) is False  # B n'est pas la cible
        assert core.is_open(d, a)
        assert core.close_target(d, a) is True
        assert core.current_target(d) is None
        assert core.close_target(d, a) is False  # déjà fermée


def test_open_unknown_session_raises():
    with store.db(True) as d:
        with pytest.raises(KeyError):
            core.open_target(d, 9999)


def test_api_open_target_listing_and_close():
    c = client()
    with store.db(True) as d:
        a = make_session(d, "A")
        b = make_session(d, "B")
    # Aucune cible au départ
    assert c.get("/api/v1/target").json() == {
        "sid": None,
        "is_open": False,
        "rev": None,
        "since": None,
    }
    # Ouvre A via l'API
    response = c.post(f"/api/v1/sessions/{a}/open")
    assert response.status_code == 200
    assert response.json()["is_open"] is True
    assert response.json()["sid"] == a
    # La liste expose is_open sur A seulement
    listing = c.get("/api/v1/sessions").json()
    states = {s["id"]: s["is_open"] for s in listing}
    assert states[a] is True and states[b] is False
    # Le détail expose is_open
    assert c.get(f"/api/v1/sessions/{a}").json()["is_open"] is True
    assert c.get(f"/api/v1/sessions/{b}").json()["is_open"] is False
    # GET /target
    target = c.get("/api/v1/target").json()
    assert target["sid"] == a and target["is_open"] is True
    # Bascule vers B : A se ferme implicitement
    c.post(f"/api/v1/sessions/{b}/open")
    states = {s["id"]: s["is_open"] for s in c.get("/api/v1/sessions").json()}
    assert states[a] is False and states[b] is True
    # Fermeture explicite
    response = c.post(f"/api/v1/sessions/{b}/close")
    assert response.json()["is_open"] is False
    assert c.get("/api/v1/target").json()["sid"] is None
    # Session inconnue → 404
    assert c.post("/api/v1/sessions/9999/open").status_code == 404


def test_migration_from_active_values():
    """#115 : les sessions `active` existantes deviennent la cible à l'init."""
    with store.db(True) as d:
        sid = make_session(d, "En cours", active=time.time())
        core.create(d, "Ancienne", active=time.time() - 3600)  # trop vieille
    # Simule une installation mise à jour : runtime sans open-target
    with store.db(True) as d:
        d.execute("delete from runtime where key='open-target'")
        core.migrate_active_to_target(d)
        assert core.current_target(d)["sid"] == sid
        # Idempotent
        core.migrate_active_to_target(d)
        assert core.current_target(d)["sid"] == sid


def test_migration_ignores_stale_active():
    with store.db(True) as d:
        make_session(d, "Vieille", active=time.time() - 3600)
        core.migrate_active_to_target(d)
        assert core.current_target(d) is None


def test_live_conversation_opens_unique_target():
    """#115 : live.conversation rattache l'acquisition à une cible ouverte."""
    with store.db(True) as d:
        sid = live.conversation(d, time.time())
        assert core.is_open(d, sid)
        assert core.current_target(d)["sid"] == sid
        # La session est bien celle rattachee a l'acquisition (active reciente)
        assert core.session(d, sid)["active"] is not None
