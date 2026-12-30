"""Indicateur AppIndicator/StatusNotifier pour l'applet Ambient.

Nécessite PyGObject avec AppIndicator3 (fourni par Ubuntu). Le code est protégé
par des gardes d'import pour permettre les tests sans bureau GNOME.
"""

import threading
from typing import Any

from .controller import Controller
from .state import ConnectionState

try:
    import gi  # type: ignore[import-not-found]

    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3, GLib, Gtk  # type: ignore[import-not-found]

    HAS_APPINDICATOR = True
except (ImportError, ValueError):
    HAS_APPINDICATOR = False
    AppIndicator3 = GLib = Gtk = Any  # type: ignore[assignment,misc]

# Icônes standards freedesktop, lisibles en themes clair/sombre.
ICONS = {
    "active": "media-record",
    "paused": "media-playback-pause",
    "busy": "system-run",
    "error": "dialog-warning",
    "offline": "network-offline",
    "unknown": "dialog-question",
}


def icon_for(state) -> str:
    if state.connection == ConnectionState.UNREACHABLE:
        return ICONS["offline"]
    if state.connection == ConnectionState.UNKNOWN:
        return ICONS["unknown"]
    if state.connection == ConnectionState.CONNECTING:
        return ICONS["busy"]
    if state.connection == ConnectionState.DEGRADED:
        return ICONS["error"]
    if state.record_cmd.pending or state.live_cmd.pending:
        return ICONS["busy"]
    if state.effective_record():
        return ICONS["active"]
    return ICONS["paused"]


class AppletIndicator:
    def __init__(self, controller: Controller | None = None):
        self.controller = controller or Controller()
        self.indicator: Any = None
        self.menu: Any = None
        self._running = False

    def start(self):
        if not HAS_APPINDICATOR:
            raise RuntimeError("AppIndicator3 indisponible (PyGObject manquant)")
        GLib.threads_init()
        self.indicator = AppIndicator3.Indicator.new(  # type: ignore[attr-defined]
            "ambient",
            ICONS["unknown"],
            AppIndicator3.IndicatorStatus.ACTIVE,  # type: ignore[attr-defined]
        )
        self.indicator.set_title("Ambient")
        self.indicator.set_icon_full(ICONS["unknown"], "Ambient — état inconnu")
        self.menu = Gtk.Menu()  # type: ignore[attr-defined]
        self._build_menu()
        self.indicator.set_menu(self.menu)
        self._running = True
        self._refresh_loop()

    def _build_menu(self):
        for child in self.menu.get_children():
            self.menu.remove(child)
        s = self.controller.state

        item = Gtk.MenuItem(label=s.label())  # type: ignore[attr-defined]
        item.set_sensitive(False)
        self.menu.append(item)
        self.menu.append(Gtk.SeparatorMenuItem())  # type: ignore[attr-defined]

        rec_label = (
            "Reprendre l’enregistrement"
            if s.effective_record() is False
            else "Suspendre l’enregistrement"
        )
        rec = Gtk.MenuItem(label=rec_label)  # type: ignore[attr-defined]
        rec.set_sensitive(s.effective_record() is not None and not s.record_cmd.pending)
        rec.connect("activate", lambda *_: self._on_record())
        self.menu.append(rec)

        live_on = s.effective_live()
        live_label = (
            "Désactiver la transcription en direct"
            if live_on
            else "Activer la transcription en direct"
        )
        live = Gtk.MenuItem(label=live_label)  # type: ignore[attr-defined]
        live.set_sensitive(live_on is not None and not s.live_cmd.pending)
        live.connect("activate", lambda *_: self._on_live())
        self.menu.append(live)

        self.menu.append(Gtk.SeparatorMenuItem())  # type: ignore[attr-defined]

        open_item = Gtk.MenuItem(label="Ouvrir Ambient")  # type: ignore[attr-defined]
        open_item.connect("activate", lambda *_: self.controller.open_ui())
        self.menu.append(open_item)

        diag_item = Gtk.MenuItem(label="Diagnostics")  # type: ignore[attr-defined]
        diag_item.connect("activate", lambda *_: self.controller.open_diagnostics())
        self.menu.append(diag_item)

        self.menu.show_all()

    def _on_record(self):
        threading.Thread(target=self._record_worker, daemon=True).start()

    def _record_worker(self):
        s = self.controller.state
        target = not s.effective_record()
        self.controller.set_record(target)
        GLib.idle_add(self._redraw)  # type: ignore[attr-defined]

    def _on_live(self):
        threading.Thread(target=self._live_worker, daemon=True).start()

    def _live_worker(self):
        s = self.controller.state
        target = not s.effective_live()
        self.controller.set_live(target)
        GLib.idle_add(self._redraw)  # type: ignore[attr-defined]

    def _redraw(self):
        if not self._running:
            return False
        s = self.controller.state
        self.indicator.set_icon_full(icon_for(s), s.label())
        self._build_menu()
        return False

    def _refresh_loop(self):
        def tick():
            if not self._running:
                return False
            self.controller.refresh()
            GLib.idle_add(self._redraw)  # type: ignore[attr-defined]
            return True

        GLib.timeout_add_seconds(5, tick)  # type: ignore[attr-defined]
        Gtk.main()  # type: ignore[attr-defined]

    def stop(self):
        self._running = False
        if HAS_APPINDICATOR:
            Gtk.main_quit()  # type: ignore[attr-defined]


def main():
    if not HAS_APPINDICATOR:
        raise SystemExit(
            "AppIndicator3 requis. Installer python3-gi et gir1.2-appindicator3-0.1."
        )
    indicator = AppletIndicator()
    indicator.start()


if __name__ == "__main__":
    main()
