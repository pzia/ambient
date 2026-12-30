#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

PROJECT_NAME = "ambient-transcriber"
SERVICE = "ambient-transcriber.service"
API_SERVICE = "ambient-transcriber-api.service"
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?$")
MAX_FILES = 10000
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024): digest.update(chunk)
    return digest.hexdigest()


def parse_version(value: str) -> tuple[int, int, int, str]:
    if not VERSION_RE.fullmatch(value): raise ValueError(f"Version invalide: {value!r}")
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)(.*)$", value)
    assert match
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4)


def safe_extract(zip_path: Path, destination: Path) -> None:
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES: raise ValueError(f"Archive trop volumineuse: {len(infos)} fichiers")
        total = sum(info.file_size for info in infos)
        if total > MAX_UNCOMPRESSED_BYTES: raise ValueError(f"Archive décompressée trop volumineuse: {total} octets")
        for info in infos:
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts: raise ValueError(f"Chemin dangereux dans l'archive: {info.filename}")
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode): raise ValueError(f"Lien symbolique interdit dans l'archive: {info.filename}")
            target = (destination / Path(*path.parts)).resolve()
            if destination.resolve() not in target.parents and target != destination.resolve(): raise ValueError(f"Extraction hors destination: {info.filename}")
        archive.extractall(destination)


def locate_project_root(extracted: Path) -> Path:
    candidates = []
    for pyproject in extracted.rglob("pyproject.toml"):
        root = pyproject.parent
        if (root / "VERSION").is_file() and (root / "src" / "ambient_transcriber").is_dir():
            text = pyproject.read_text(encoding="utf-8", errors="replace")
            if f'name = "{PROJECT_NAME}"' in text: candidates.append(root)
    if len(candidates) != 1: raise ValueError(f"Le ZIP doit contenir exactement un projet {PROJECT_NAME}; trouvé: {len(candidates)}")
    return candidates[0]


def ensure_app_venv(install_root: Path) -> Path:
    """Create/reuse the persistent application venv used by CLI and services."""
    venv = install_root / "venv"
    py = venv / "bin" / "python"
    if py.is_file():
        return py
    base_python = shutil.which("python3") or sys.executable
    try:
        subprocess.run([base_python, "-m", "venv", str(venv)], check=True)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            "Impossible de créer le venv Ambient. Sous Ubuntu/Debian, installer "
            "python3-venv (sudo apt install python3-venv), puis relancer la mise à jour."
        ) from exc
    if not py.is_file():
        raise SystemExit(f"Venv Ambient incomplet: {py} absent")
    try:
        subprocess.run([str(py), "-m", "pip", "--version"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"pip indisponible dans le venv Ambient: {venv}") from exc
    return py


def write_wrapper(bin_path: Path, install_root: Path, python_path: Path | None = None) -> None:
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    if python_path is None:
        python_path = install_root / "venv" / "bin" / "python"
    content = f'''#!/usr/bin/env bash
set -euo pipefail
ROOT={str(install_root)!r}
PY={str(python_path)!r}
export PYTHONPATH="$ROOT/current/src${{PYTHONPATH:+:$PYTHONPATH}}"
if [[ ! -x "$PY" ]]; then
  echo "Venv Ambient manquant: $PY. Réinstaller/mettre à jour Ambient." >&2
  exit 70
fi
exec "$PY" -m ambient_transcriber "$@"
'''
    temp = bin_path.with_suffix(".new"); temp.write_text(content, encoding="utf-8"); temp.chmod(0o755); os.replace(temp, bin_path)


def install_config(project_root: Path, config_home: Path) -> None:
    target_dir = config_home / "ambient-transcriber"; target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "config.toml"
    if not target.exists(): shutil.copy2(project_root / "config" / "config.example.toml", target); target.chmod(0o600)


def install_units(project_root: Path, config_home: Path) -> None:
    unit_dir = config_home / "systemd" / "user"; unit_dir.mkdir(parents=True, exist_ok=True)
    for obsolete in unit_dir.glob("ambient-transcriber-v*.service"):
        obsolete.unlink(missing_ok=True)
    shutil.copy2(project_root / "systemd" / SERVICE, unit_dir / SERVICE)
    api = project_root / "systemd" / API_SERVICE
    if api.is_file(): shutil.copy2(api, unit_dir / API_SERVICE)


def systemctl_user(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", "--user", *args], text=True, capture_output=True, check=check)


def main() -> int:
    parser = argparse.ArgumentParser(description="Mise à jour atomique d'Ambient Transcriber depuis un ZIP")
    parser.add_argument("zip", type=Path); parser.add_argument("--install-root", type=Path, default=Path.home()/".local/share/ambient-transcriber")
    parser.add_argument("--sha256"); parser.add_argument("--allow-downgrade", action="store_true"); parser.add_argument("--allow-reinstall", action="store_true"); parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args()

    zip_path = args.zip.expanduser().resolve()
    if not zip_path.is_file(): parser.error(f"ZIP introuvable: {zip_path}")
    actual_hash = sha256_file(zip_path)
    if args.sha256 and actual_hash.lower() != args.sha256.lower(): raise SystemExit(f"SHA-256 incorrect. attendu={args.sha256} obtenu={actual_hash}")

    install_root = args.install_root.expanduser().resolve(); releases = install_root/"releases"; releases.mkdir(parents=True, exist_ok=True)
    current_link = install_root/"current"; config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")); bin_path = Path.home()/".local/bin/ambient-transcriber"
    current_version = None; previous_target = None
    if current_link.is_symlink():
        previous_target = os.readlink(current_link); vf = current_link/"VERSION"
        if vf.is_file(): current_version = vf.read_text(encoding="utf-8").strip()
    service_active = shutil.which("systemctl") is not None and systemctl_user("is-active", "--quiet", SERVICE).returncode == 0
    api_active = shutil.which("systemctl") is not None and systemctl_user("is-active", "--quiet", API_SERVICE).returncode == 0

    with tempfile.TemporaryDirectory(prefix="ambient-update-", dir=install_root) as temp_dir:
        extracted = Path(temp_dir)/"extracted"; extracted.mkdir(); safe_extract(zip_path, extracted); project_root = locate_project_root(extracted)
        version = (project_root/"VERSION").read_text(encoding="utf-8").strip(); incoming = parse_version(version)
        with (project_root/"pyproject.toml").open("rb") as handle: pyproject = tomllib.load(handle)
        declared = str(pyproject.get("project",{}).get("version",""))
        if declared != version: raise SystemExit(f"Versions incohérentes: VERSION={version}, pyproject={declared}")
        required = [project_root/"config/config.example.toml", project_root/f"systemd/{SERVICE}", project_root/"scripts/update_from_zip.py"]
        missing = [str(p.relative_to(project_root)) for p in required if not p.is_file()]
        if missing: raise SystemExit("Release incomplète: "+", ".join(missing))
        if current_version and incoming == parse_version(current_version) and not args.allow_reinstall:
            print(f"Version {version} déjà active; archive validée, aucune modification."); print(f"ZIP SHA-256: {actual_hash}"); return 0
        if current_version and not args.allow_downgrade and incoming < parse_version(current_version): raise SystemExit(f"Refus du downgrade {current_version} -> {version}; utiliser --allow-downgrade")

        subprocess.run([sys.executable,"-m","compileall","-q",str(project_root/"src")], check=True)
        env=os.environ.copy(); env["PYTHONPATH"]=str(project_root/"src")
        # Les tests de release ne doivent jamais lire/écrire la config, la DB, le
        # runtime ou les secrets réels de l'utilisateur. L'updater 1.12.1+ les
        # exécute dans des racines XDG jetables.
        test_xdg = Path(temp_dir) / "test-xdg"
        for name in ("config", "data", "runtime"):
            (test_xdg / name).mkdir(parents=True, exist_ok=True)
        env["XDG_CONFIG_HOME"] = str(test_xdg / "config")
        env["XDG_DATA_HOME"] = str(test_xdg / "data")
        env["XDG_RUNTIME_DIR"] = str(test_xdg / "runtime")
        subprocess.run([sys.executable,"-m","ambient_transcriber","--version"], env=env, check=True, stdout=subprocess.PIPE, text=True)
        subprocess.run([sys.executable,"-m","unittest","discover","-s",str(project_root/"tests"),"-q"], env=env, check=True)

        release_dir=releases/version; staged=releases/f".{version}.staging-{os.getpid()}"
        if staged.exists(): shutil.rmtree(staged)
        shutil.copytree(project_root, staged, ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
        if release_dir.exists(): shutil.rmtree(release_dir)
        os.replace(staged, release_dir); install_config(release_dir, config_home); install_units(release_dir, config_home)
        venv_python = ensure_app_venv(install_root)
        write_wrapper(bin_path, install_root, venv_python)

        new_link=install_root/".current.new"
        if new_link.exists() or new_link.is_symlink(): new_link.unlink()
        new_link.symlink_to(Path("releases")/version); os.replace(new_link, current_link)
        try:
            subprocess.run([str(bin_path),"--version"], check=True, stdout=subprocess.PIPE, text=True)
            subprocess.run([str(bin_path),"db-init"], check=True, stdout=subprocess.PIPE, text=True)
        except Exception:
            if previous_target:
                rollback=install_root/".current.rollback"
                if rollback.exists() or rollback.is_symlink(): rollback.unlink()
                rollback.symlink_to(previous_target); os.replace(rollback,current_link)
            raise

    if shutil.which("systemctl"):
        systemctl_user("daemon-reload")
        if not args.no_restart:
            if service_active: systemctl_user("restart", SERVICE, check=True)
            if api_active: systemctl_user("restart", API_SERVICE, check=True)

    print(f"Mise à jour installée: {current_version or 'aucune'} -> {version}")
    print(f"ZIP SHA-256: {actual_hash}")
    print(f"Version active: {current_link}")
    return 0


if __name__ == "__main__": raise SystemExit(main())
