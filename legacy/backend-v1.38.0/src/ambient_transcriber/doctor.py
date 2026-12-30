from __future__ import annotations

import os
import platform
import sqlite3
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import AppConfig
from .util import clamp_text, parse_key_value_lines, run, which


@dataclass(slots=True)
class Check:
    id: str
    label: str
    ok: bool
    required: bool
    detail: str
    remediation: str | None = None


REQUIRED_COMMANDS = {
    "pw-dump": "sudo apt install pipewire-bin",
    "wpctl": "sudo apt install wireplumber",
    "pactl": "sudo apt install pulseaudio-utils",
    "ffmpeg": "sudo apt install ffmpeg",
    "ffprobe": "sudo apt install ffmpeg",
}

OPTIONAL_COMMANDS = {
    "pw-record": "sudo apt install pipewire-bin",
    "systemctl": "sudo apt install systemd",
}


def _command_version(command: str) -> str:
    candidates = ([command, "--version"], [command, "-V"], [command, "-h"])
    for candidate in candidates:
        try:
            proc = run(candidate, timeout=5, check=False)
        except Exception:
            continue
        text = (proc.stdout or proc.stderr or "").strip().splitlines()
        if text:
            return clamp_text(text[0], 160)
    return which(command) or "présent"


def collect_doctor(config: AppConfig) -> dict[str, Any]:
    checks: list[Check] = []
    os_release = {}
    release_path = Path("/etc/os-release")
    if release_path.is_file():
        os_release = parse_key_value_lines(release_path.read_text(encoding="utf-8", errors="replace"))
    ubuntu_ok = os_release.get("ID") == "ubuntu" and os_release.get("VERSION_ID") == "24.04"
    checks.append(Check(
        "ENV-001", "Ubuntu 24.04", ubuntu_ok, True,
        f"{os_release.get('PRETTY_NAME', platform.platform())}",
        None if ubuntu_ok else "Cette release est validée pour Ubuntu 24.04.",
    ))

    py_ok = sys.version_info >= (3, 11)
    checks.append(Check(
        "ENV-002", "Python >= 3.11", py_ok, True,
        sys.version.split()[0],
        None if py_ok else "Installer Python 3.11 ou supérieur.",
    ))

    for command, remediation in REQUIRED_COMMANDS.items():
        present = which(command) is not None
        checks.append(Check(
            f"CMD-{command}", command, present, True,
            _command_version(command) if present else "absent",
            None if present else remediation,
        ))
    for command, remediation in OPTIONAL_COMMANDS.items():
        present = which(command) is not None
        checks.append(Check(
            f"CMD-{command}", command, present, False,
            _command_version(command) if present else "absent",
            None if present else remediation,
        ))

    runtime = config.audio.temp_root.expanduser()
    runtime_ok = False
    runtime_detail = str(runtime)
    try:
        runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
        probe = runtime / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        runtime_ok = os.access(runtime, os.W_OK)
    except OSError as exc:
        runtime_detail = f"{runtime}: {exc}"
    checks.append(Check(
        "ENV-003", "Répertoire audio temporaire", runtime_ok, True,
        runtime_detail,
        None if runtime_ok else "Vérifier XDG_RUNTIME_DIR et les permissions de /run/user/<uid>.",
    ))

    pulse_ok = False
    pulse_detail = "pactl indisponible"
    if which("pactl"):
        proc = run(["pactl", "info"], timeout=8, check=False)
        pulse_ok = proc.returncode == 0
        pulse_detail = clamp_text(proc.stdout or proc.stderr, 500)
    checks.append(Check(
        "AUD-001", "Compatibilité PulseAudio de PipeWire", pulse_ok, True,
        pulse_detail,
        None if pulse_ok else "Démarrer pipewire-pulse : systemctl --user restart pipewire pipewire-pulse wireplumber",
    ))

    pipewire_ok = False
    pipewire_detail = "pw-dump indisponible"
    if which("pw-dump"):
        proc = run(["pw-dump", "--no-colors"], timeout=10, check=False)
        pipewire_ok = proc.returncode == 0 and proc.stdout.lstrip().startswith("[")
        pipewire_detail = "graphe JSON accessible" if pipewire_ok else clamp_text(proc.stderr or proc.stdout, 500)
    checks.append(Check(
        "AUD-002", "Graphe PipeWire", pipewire_ok, True,
        pipewire_detail,
        None if pipewire_ok else "Vérifier les services utilisateur PipeWire/WirePlumber.",
    ))

    fts5_ok = False
    fts5_detail = ""
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE test_fts USING fts5(content)")
        con.close()
        fts5_ok = True
        fts5_detail = sqlite3.sqlite_version
    except sqlite3.Error as exc:
        fts5_detail = str(exc)
    checks.append(Check(
        "DB-001", "SQLite FTS5", fts5_ok, True,
        fts5_detail,
        None if fts5_ok else "Installer une version de SQLite/Python compilée avec FTS5.",
    ))

    secret_file = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ambient-transcriber" / "secrets.env"
    try:
        provider = config.provider(config.speech.provider)
        provider_defined = bool(provider.base_url.strip())
        api_key_present = bool(provider.api_key) or secret_file.is_file()
        detail = f"provider={config.speech.provider}, type={provider.type}, base_url={'définie' if provider_defined else 'absente'}, credentials={'présents' if api_key_present else 'absents'}"
        checks.append(Check(
            "PRV-001", "Provider STT configuré", provider_defined and api_key_present, False,
            detail,
            None if provider_defined and api_key_present else "Configurer [providers.main], [speech], puis ambient-transcriber configure-key",
        ))
    except ValueError as exc:
        checks.append(Check("PRV-001", "Provider STT configuré", False, False, str(exc), "Corriger [speech].provider dans config.toml"))

    return {
        "ok": all(check.ok for check in checks if check.required),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "uid": os.getuid(),
        },
        "checks": [asdict(check) for check in checks],
    }


def format_doctor(report: dict[str, Any]) -> str:
    lines = []
    for check in report["checks"]:
        status = "OK" if check["ok"] else ("ECHEC" if check["required"] else "OPTION")
        lines.append(f"[{status:6}] {check['id']:<13} {check['label']}: {check['detail']}")
        if check.get("remediation") and not check["ok"]:
            lines.append(f"         → {check['remediation']}")
    lines.append("")
    lines.append("Diagnostic global: " + ("OK" if report["ok"] else "ECHEC"))
    return "\n".join(lines)
