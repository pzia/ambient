"""Tests de l'applet GNOME avec backend simulé. Aucun bureau GNOME requis."""

import pytest

from ambient.applet import state as st
from ambient.applet.client import AppletError, Refused, Timeout, Unreachable
from ambient.applet.controller import Controller


class FakeClient:
    """Backend simulé : configurable pour tester tous les scénarios."""

    def __init__(self):
        self.record = False
        self.live = True
        self.streams = 0
        self.fail_mode = None  # None | "timeout" | "unreachable" | "refused" | "error"
        self.status_calls = 0
        self.record_calls = []
        self.live_calls = []

    def get_status(self):
        self.status_calls += 1
        if self.fail_mode == "timeout":
            raise Timeout("timeout")
        if self.fail_mode == "unreachable":
            raise Unreachable("injoignable")
        if self.fail_mode == "refused":
            raise Refused("non autorisé")
        if self.fail_mode == "error":
            raise AppletError("HTTP 500")
        return {
            "record": self.record,
            "live": self.live,
            "streams": self.streams,
            "pending_clips": 0,
            "mounted": True,
        }

    def set_record(self, enabled):
        self.record_calls.append(enabled)
        if self.fail_mode == "timeout":
            raise Timeout("timeout")
        if self.fail_mode == "unreachable":
            raise Unreachable("injoignable")
        if self.fail_mode == "refused":
            raise Refused("non autorisé")
        if self.fail_mode == "error":
            raise AppletError("HTTP 500")
        self.record = enabled
        return enabled

    def set_live(self, enabled):
        self.live_calls.append(enabled)
        if self.fail_mode == "timeout":
            raise Timeout("timeout")
        if self.fail_mode == "unreachable":
            raise Unreachable("injoignable")
        if self.fail_mode == "refused":
            raise Refused("non autorisé")
        if self.fail_mode == "error":
            raise AppletError("HTTP 500")
        self.live = enabled
        return enabled

    def open_url(self):
        return "http://127.0.0.1:8765/#token"


@pytest.fixture
def controller():
    return Controller(client=FakeClient())


# --- Machine à états : état initial ---


def test_initial_state_unknown():
    s = st.AppletState()
    assert s.connection == st.ConnectionState.UNKNOWN
    assert s.effective_record() is None
    assert s.effective_live() is None
    assert "inconnu" in s.label()


# --- Quatre combinaisons Record/Live ---


@pytest.mark.parametrize("record,live", [(True, True), (True, False), (False, True), (False, False)])
def test_four_combinations(controller, record, live):
    c = controller.client
    c.record = record
    c.live = live
    assert controller.refresh()
    assert controller.state.effective_record() == record
    assert controller.state.effective_live() == live
    assert controller.state.connection == st.ConnectionState.OK


# --- Indépendance Record / Live ---


def test_record_command_does_not_touch_live(controller):
    c = controller.client
    c.record = True
    c.live = True
    controller.refresh()
    assert controller.set_record(False)
    assert c.record is False
    assert c.live is True  # Live inchangé
    assert controller.state.effective_live() is True


def test_live_command_does_not_touch_record(controller):
    c = controller.client
    c.record = True
    c.live = True
    controller.refresh()
    assert controller.set_live(False)
    assert c.live is False
    assert c.record is True  # Record inchangé
    assert controller.state.effective_record() is True


# --- Requête en cours vs succès confirmé ---


def test_pending_command_hides_state(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    # Simule une commande en cours sans réponse
    controller.state.on_command_sent("record", False)
    assert controller.state.effective_record() is None
    assert controller.state.record_cmd.pending


def test_confirmed_success_updates_state(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    assert controller.set_record(False)
    assert controller.state.effective_record() is False
    assert not controller.state.record_cmd.pending


# --- Échec, timeout, backend injoignable ---


@pytest.mark.parametrize("mode,expected_conn", [
    ("timeout", st.ConnectionState.OK),  # timeout sur commande ne change pas la connexion
    ("unreachable", st.ConnectionState.UNREACHABLE),
    ("refused", st.ConnectionState.UNREACHABLE),
    ("error", st.ConnectionState.OK),
])
def test_command_failures(controller, mode, expected_conn):
    c = controller.client
    c.record = True
    controller.refresh()
    c.fail_mode = mode
    result = controller.set_record(False)
    assert result is False
    assert controller.state.record_cmd.failed
    if mode in ("unreachable", "refused"):
        assert controller.state.effective_record() is None


def test_refresh_unreachable(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    assert controller.state.effective_record() is True
    c.fail_mode = "unreachable"
    assert not controller.refresh()
    assert controller.state.connection == st.ConnectionState.UNREACHABLE
    assert controller.state.effective_record() is None  # jamais affirmer capture active
    assert controller.state.effective_live() is None


def test_reconnection_resync(controller):
    c = controller.client
    c.record = False
    controller.refresh()
    assert controller.state.effective_record() is False
    # Backend injoignable
    c.fail_mode = "unreachable"
    controller.refresh()
    assert controller.state.effective_record() is None
    # Reconnexion : resynchronisation
    c.fail_mode = None
    c.record = True  # changé depuis l'UI ou la CLI
    assert controller.refresh()
    assert controller.state.effective_record() is True


# --- Resynchronisation après commande externe (UI/CLI) ---


def test_external_change_resync(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    # Changement via UI ou CLI (simulé par modification directe du fake)
    c.record = False
    assert controller.refresh()
    assert controller.state.effective_record() is False


# --- Aucun succès fictif après timeout ---


def test_no_fictitious_success_on_timeout(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    c.fail_mode = "timeout"
    assert not controller.set_record(False)
    # L'état Record reste à sa dernière valeur confirmée (True), pas de faux succès
    assert controller.state.record is True
    assert controller.state.record_cmd.failed
    assert controller.state.record_cmd.error == "timeout"


# --- Libellés sans donnée privée ---


def test_labels_no_private_data(controller):
    c = controller.client
    c.record = True
    c.live = True
    c.streams = 3
    controller.refresh()
    label = controller.state.label()
    #Aucun texte de conversation, nom de locuteur ou audio dans le libellé
    for forbidden in ("@", "!", "#", "Amelie", "nathalie"):
        assert forbidden not in label
    assert "enregistrement" in label


def test_label_unreachable(controller):
    c = controller.client
    c.fail_mode = "unreachable"
    controller.refresh()
    assert "injoignable" in controller.state.label()


def test_label_degraded(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    controller.state.on_degraded("anomalie")
    assert "dégradé" in controller.state.label()


# --- Toggle ---


def test_toggle_record(controller):
    c = controller.client
    c.record = True
    controller.refresh()
    assert controller.toggle_record()
    assert c.record is False


def test_toggle_live(controller):
    c = controller.client
    c.live = True
    controller.refresh()
    assert controller.toggle_live()
    assert c.live is False


def test_toggle_when_unknown(controller):
    c = controller.client
    c.fail_mode = "unreachable"
    controller.refresh()
    assert not controller.toggle_record()
    assert not controller.toggle_live()
