"""Contrôleur JavaScript de l'extension. Node est déjà installé pour le frontend en CI."""

import subprocess
from pathlib import Path


def test_gnome_controller():
    tests = Path(__file__).parent
    extension = tests.parent / "gnome-extension" / "ambient-applet@ambient"
    for module in ("extension.js", "api.js"):
        subprocess.run(["node", "--check", extension / module], check=True, timeout=10)
    subprocess.run(
        ["node", tests / "gnome_controller.test.mjs"], check=True, timeout=20
    )
