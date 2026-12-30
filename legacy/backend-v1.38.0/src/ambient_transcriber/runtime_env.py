from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

APP_NAME = "ambient-transcriber"
VENV_DIRNAME = "venv"
_BOOTSTRAP_ENV = "AMBIENT_TRANSCRIBER_VENV_BOOTSTRAPPED"


def installed_layout() -> tuple[Path, Path] | None:
    """Return (install_root, release_root) only for an installed release."""
    here = Path(__file__).resolve()
    try:
        release_root = here.parents[2]
        releases_dir = release_root.parent
        install_root = releases_dir.parent
    except IndexError:
        return None
    if releases_dir.name != "releases":
        return None
    current = install_root / "current"
    if not current.exists() and not current.is_symlink():
        return None
    try:
        if current.resolve() != release_root.resolve():
            return None
    except OSError:
        return None
    if not (release_root / "VERSION").is_file():
        return None
    return install_root, release_root


def app_venv_path(install_root: Path) -> Path:
    return install_root / VENV_DIRNAME


def app_venv_python(install_root: Path) -> Path:
    return app_venv_path(install_root) / "bin" / "python"


def _same_executable(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def running_in_app_venv(install_root: Path) -> bool:
    return _same_executable(Path(sys.executable), app_venv_python(install_root))


def ensure_app_venv(install_root: Path, *, python_executable: str | None = None) -> Path:
    """Create the persistent application venv if missing, without installing extras."""
    venv = app_venv_path(install_root)
    py = app_venv_python(install_root)
    if py.is_file():
        return py
    install_root.mkdir(parents=True, exist_ok=True)
    base_python = python_executable or shutil.which("python3") or sys.executable
    try:
        subprocess.run([base_python, "-m", "venv", str(venv)], check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            "Impossible de créer l'environnement Python persistant Ambient. "
            "Sous Ubuntu/Debian, installer d'abord python3-venv "
            "(sudo apt install python3-venv), puis relancer la mise à jour."
        ) from exc
    if not py.is_file():
        raise RuntimeError(f"Venv Ambient créé sans interpréteur attendu: {py}")
    try:
        subprocess.run(
            [str(py), "-m", "pip", "--version"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"pip indisponible dans le venv Ambient: {venv}") from exc
    return py


def write_installed_launcher(install_root: Path) -> Path:
    """Write the stable launcher so subsequent starts enter the venv directly."""
    target = Path.home() / ".local" / "bin" / APP_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    py = app_venv_python(install_root)
    content = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"ROOT={str(install_root)!r}\n"
        f"PY={str(py)!r}\n"
        'export PYTHONPATH="$ROOT/current/src${PYTHONPATH:+:$PYTHONPATH}"\n'
        'if [[ ! -x "$PY" ]]; then\n'
        '  echo "Venv Ambient manquant: $PY. Réinstaller/mettre à jour Ambient." >&2\n'
        "  exit 70\n"
        "fi\n"
        'exec "$PY" -m ambient_transcriber "$@"\n'
    )
    tmp = target.with_suffix(".new")
    tmp.write_text(content, encoding="utf-8")
    tmp.chmod(0o755)
    os.replace(tmp, target)
    return target


def bootstrap_installed_runtime() -> None:
    """Re-exec an installed CLI/service inside the persistent application venv.

    This is also the compatibility path for 1.14.0 -> 1.14.1: the 1.14.0
    updater writes a launcher that invokes system python3. The first 1.14.1
    start creates/reuses the app venv, rewrites the stable launcher, then
    re-execs itself inside the venv. Extracted release tests never qualify as
    an installed layout and therefore never touch the user's environment.
    """
    layout = installed_layout()
    if layout is None:
        return
    install_root, _release_root = layout
    if running_in_app_venv(install_root):
        return
    if os.environ.get(_BOOTSTRAP_ENV) == "1":
        raise RuntimeError("Boucle de bootstrap du venv Ambient détectée")
    py = ensure_app_venv(install_root)
    write_installed_launcher(install_root)
    env = os.environ.copy()
    env[_BOOTSTRAP_ENV] = "1"
    os.execve(str(py), [str(py), "-m", "ambient_transcriber", *sys.argv[1:]], env)


def runtime_environment_status() -> dict[str, Any]:
    layout = installed_layout()
    if layout is None:
        return {
            "installed_layout": False,
            "running_python": sys.executable,
            "venv_path": None,
            "running_in_app_venv": False,
        }
    install_root, release_root = layout
    venv = app_venv_path(install_root)
    return {
        "installed_layout": True,
        "install_root": str(install_root),
        "release_root": str(release_root),
        "running_python": sys.executable,
        "venv_path": str(venv),
        "venv_python": str(app_venv_python(install_root)),
        "venv_exists": app_venv_python(install_root).is_file(),
        "running_in_app_venv": running_in_app_venv(install_root),
    }


def install_speaker_neural_package(*, upgrade: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Install only the optional neural runtime into Ambient's persistent venv."""
    layout = installed_layout()
    if layout is None:
        raise RuntimeError("speaker-neural-install doit être exécuté depuis une installation Ambient")
    install_root, _ = layout
    py = ensure_app_venv(install_root)
    cmd = [str(py), "-m", "pip", "install"]
    if upgrade:
        cmd.append("--upgrade")
    cmd.append("speakeronnx")
    result: dict[str, Any] = {
        "venv": str(app_venv_path(install_root)),
        "python": str(py),
        "package": "speakeronnx",
        "upgrade": bool(upgrade),
        "dry_run": bool(dry_run),
        "command": cmd,
    }
    if dry_run:
        return result
    proc = subprocess.run(cmd, text=True)
    result["returncode"] = proc.returncode
    if proc.returncode != 0:
        raise RuntimeError(f"Installation de speakeronnx échouée (code {proc.returncode})")
    result["installed"] = True
    return result


def install_stt_whisper_package(*, upgrade: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Install faster-whisper into Ambient's persistent venv on explicit request."""
    layout = installed_layout()
    if layout is None:
        raise RuntimeError("stt-whisper-install doit être exécuté depuis une installation Ambient")
    install_root, _ = layout
    py = ensure_app_venv(install_root)
    cmd = [str(py), "-m", "pip", "install"]
    if upgrade:
        cmd.append("--upgrade")
    cmd.append("faster-whisper>=1.1.0")
    result: dict[str, Any] = {
        "venv": str(app_venv_path(install_root)),
        "python": str(py),
        "package": "faster-whisper",
        "upgrade": bool(upgrade),
        "dry_run": bool(dry_run),
        "command": cmd,
    }
    if dry_run:
        return result
    proc = subprocess.run(cmd, text=True)
    result["returncode"] = proc.returncode
    if proc.returncode != 0:
        raise RuntimeError(f"Installation de faster-whisper échouée (code {proc.returncode})")
    result["installed"] = True
    return result


def install_stt_whisper_model(model: str, output_dir: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Télécharge un modèle CTranslate2 faster-whisper dans un chemin explicite."""
    layout = installed_layout()
    if layout is None:
        raise RuntimeError("stt-whisper-model-install doit être exécuté depuis une installation Ambient")
    install_root, _ = layout
    py = ensure_app_venv(install_root)
    output_dir = output_dir.expanduser().resolve()
    code = (
        "from faster_whisper.utils import download_model; "
        "import sys; "
        "print(download_model(sys.argv[1], output_dir=sys.argv[2], local_files_only=False))"
    )
    cmd = [str(py), "-c", code, str(model), str(output_dir)]
    result: dict[str, Any] = {
        "model": str(model), "output_dir": str(output_dir), "python": str(py),
        "dry_run": bool(dry_run), "command": cmd,
    }
    if dry_run:
        return result
    output_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, text=True, capture_output=True)
    result["returncode"] = proc.returncode
    result["stdout"] = proc.stdout.strip()
    result["stderr"] = proc.stderr.strip()
    if proc.returncode != 0:
        raise RuntimeError(f"Téléchargement du modèle Whisper {model} échoué: {proc.stderr.strip()}")
    result["installed"] = True
    return result
