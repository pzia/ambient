"""Machine à états de l'applet : distingue requête en cours, succès, échec, timeout, inconnu."""

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal


class ConnectionState(Enum):
    UNKNOWN = "inconnu"
    CONNECTING = "connexion"
    OK = "connecté"
    DEGRADED = "dégradé"
    UNREACHABLE = "injoignable"


@dataclass
class CommandState:
    """État d'une commande Record ou Live."""

    target: bool | None = None  # valeur demandée, None = aucune requête en cours
    started_at: float = 0.0
    failed: bool = False
    error: str = ""

    @property
    def pending(self) -> bool:
        return self.target is not None and not self.failed


@dataclass
class AppletState:
    """État complet de l'applet, miroir du backend (pas une seconde vérité)."""

    connection: ConnectionState = ConnectionState.UNKNOWN
    record: bool | None = None  # None = inconnu
    live: bool | None = None
    streams: int = 0
    record_cmd: CommandState = field(default_factory=CommandState)
    live_cmd: CommandState = field(default_factory=CommandState)
    last_error: str = ""
    updated_at: float = 0.0

    def on_connecting(self):
        self.connection = ConnectionState.CONNECTING

    def on_status(self, status: dict):
        """Met à jour depuis une réponse /status confirmée par le backend."""
        self.connection = ConnectionState.OK
        self.record = bool(status.get("record", False))
        self.live = bool(status.get("live", False))
        self.streams = int(status.get("streams", 0))
        self.last_error = ""
        self.updated_at = time.monotonic()
        # Une réponse de status annule les commandes en cours : le backend a tranché.
        self.record_cmd = CommandState()
        self.live_cmd = CommandState()

    def on_degraded(self, reason: str = ""):
        self.connection = ConnectionState.DEGRADED
        self.last_error = reason
        self.updated_at = time.monotonic()

    def on_unreachable(self, error: str = ""):
        self.connection = ConnectionState.UNREACHABLE
        self.record = None
        self.live = None
        self.streams = 0
        self.last_error = error
        self.updated_at = time.monotonic()

    def on_command_sent(self, kind: Literal["record", "live"], target: bool):
        cmd = self.record_cmd if kind == "record" else self.live_cmd
        cmd.target = target
        cmd.started_at = time.monotonic()
        cmd.failed = False
        cmd.error = ""

    def on_command_ok(self, kind: Literal["record", "live"], value: bool):
        cmd = self.record_cmd if kind == "record" else self.live_cmd
        cmd.target = None
        cmd.failed = False
        if kind == "record":
            self.record = value
        else:
            self.live = value
        self.updated_at = time.monotonic()

    def on_command_failed(self, kind: Literal["record", "live"], error: str):
        cmd = self.record_cmd if kind == "record" else self.live_cmd
        cmd.target = None
        cmd.failed = True
        cmd.error = error
        self.last_error = error
        self.updated_at = time.monotonic()

    def on_command_timeout(self, kind: Literal["record", "live"]):
        cmd = self.record_cmd if kind == "record" else self.live_cmd
        cmd.target = None
        cmd.failed = True
        cmd.error = "timeout"
        self.last_error = "timeout"
        self.updated_at = time.monotonic()

    def effective_record(self) -> bool | None:
        """État Record à afficher : ne jamais affirmer une capture non confirmée."""
        if self.record_cmd.pending:
            return None  # requête en cours : état inconnu
        if self.connection in (ConnectionState.UNREACHABLE, ConnectionState.UNKNOWN):
            return None
        return self.record

    def effective_live(self) -> bool | None:
        if self.live_cmd.pending:
            return None
        if self.connection in (ConnectionState.UNREACHABLE, ConnectionState.UNKNOWN):
            return None
        return self.live

    def label(self) -> str:
        """Libellé français court pour le menu, sans donnée privée."""
        if self.connection == ConnectionState.UNREACHABLE:
            return "Ambient injoignable"
        if self.connection == ConnectionState.UNKNOWN:
            return "Ambient — état inconnu"
        if self.connection == ConnectionState.CONNECTING:
            return "Ambient — connexion…"
        if self.connection == ConnectionState.DEGRADED:
            return "Ambient — dégradé"
        rec = self.effective_record()
        if rec is None:
            return "Ambient — état en cours…"
        if rec:
            return f"Ambient — enregistrement ({self.streams} flux)"
        return "Ambient — en pause"
