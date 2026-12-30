"""Contrôleur de l'applet : orchestre client API et machine à états."""

import webbrowser

from .client import AmbientClient, AppletError, Refused, Timeout, Unreachable
from .state import AppletState


class Controller:
    def __init__(self, client: AmbientClient | None = None):
        self.client = client or AmbientClient()
        self.state = AppletState()

    def refresh(self) -> bool:
        """Interroge /status et met à jour l'état. Retourne True si succès."""
        self.state.on_connecting()
        try:
            status = self.client.get_status()
        except (Timeout, Unreachable) as e:
            self.state.on_unreachable(str(e))
            return False
        except Refused as e:
            self.state.on_unreachable(str(e))
            return False
        except AppletError as e:
            self.state.on_degraded(str(e))
            return False
        self.state.on_status(status)
        # Signale un état dégradé si des anomalies sont remontées par le backend.
        if status.get("pending_clips", 0) > 0 or not status.get("mounted", True):
            self.state.on_degraded("anomalie backend")
        return True

    def set_record(self, enabled: bool) -> bool:
        """Commande Record. Indépendante de Live. Retourne True si confirmé."""
        self.state.on_command_sent("record", enabled)
        try:
            result = self.client.set_record(enabled)
        except Timeout:
            self.state.on_command_timeout("record")
            return False
        except (Unreachable, Refused) as e:
            self.state.on_unreachable(str(e))
            self.state.on_command_failed("record", str(e))
            return False
        except AppletError as e:
            self.state.on_command_failed("record", str(e))
            return False
        self.state.on_command_ok("record", result)
        return True

    def set_live(self, enabled: bool) -> bool:
        """Commande Live. Indépendante de Record. Retourne True si confirmé."""
        self.state.on_command_sent("live", enabled)
        try:
            result = self.client.set_live(enabled)
        except Timeout:
            self.state.on_command_timeout("live")
            return False
        except (Unreachable, Refused) as e:
            self.state.on_unreachable(str(e))
            self.state.on_command_failed("live", str(e))
            return False
        except AppletError as e:
            self.state.on_command_failed("live", str(e))
            return False
        self.state.on_command_ok("live", result)
        return True

    def toggle_record(self) -> bool:
        current = self.state.effective_record()
        if current is None:
            return False
        return self.set_record(not current)

    def toggle_live(self) -> bool:
        current = self.state.effective_live()
        if current is None:
            return False
        return self.set_live(not current)

    def open_ui(self):
        """Ouvre l'interface principale sans redémarrer les services."""
        webbrowser.open(self.client.open_url())

    def open_diagnostics(self):
        """Ouvre l'UI sur le panneau diagnostics (ancrage fragment)."""
        webbrowser.open(self.client.open_url() + "?panel=diagnostics")
