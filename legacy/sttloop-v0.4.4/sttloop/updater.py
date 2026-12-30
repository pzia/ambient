from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
import httpx

PRESERVE = {".env", ".venv", "sttloop-work", "audio"}


def _safe_extract(z: zipfile.ZipFile, dest: Path):
    root = dest.resolve()
    for member in z.infolist():
        target = (dest / member.filename).resolve()
        if root not in target.parents and target != root:
            raise RuntimeError(f"Archive non sûre: {member.filename}")
    z.extractall(dest)


def self_update(project_root: Path, url: str | None = None) -> str:
    git = project_root / ".git"
    if git.exists():
        subprocess.run(["git", "-C", str(project_root), "pull", "--ff-only"], check=True)
        _reinstall(project_root)
        return "Mise à jour Git appliquée."
    if not url:
        raise RuntimeError("Pas de dépôt Git et aucune STTLOOP_UPDATE_URL/--url configurée.")
    with tempfile.TemporaryDirectory(prefix="sttloop-update-") as td:
        td = Path(td)
        archive = td / "release.zip"
        r = httpx.get(url, timeout=120, follow_redirects=True)
        r.raise_for_status()
        archive.write_bytes(r.content)
        # Optional detached checksum at URL + .sha256. Ignore only 404.
        cr = httpx.get(url + ".sha256", timeout=30, follow_redirects=True)
        if cr.status_code == 200:
            expected = cr.text.strip().split()[0].lower()
            actual = hashlib.sha256(archive.read_bytes()).hexdigest()
            if expected != actual:
                raise RuntimeError("SHA256 de la mise à jour invalide")
        elif cr.status_code not in (404, 405):
            cr.raise_for_status()
        ext = td / "extract"
        ext.mkdir()
        with zipfile.ZipFile(archive) as z:
            _safe_extract(z, ext)
        roots = [p for p in ext.iterdir() if p.is_dir()]
        src = roots[0] if len(roots) == 1 and (roots[0] / "pyproject.toml").exists() else ext
        if not (src / "pyproject.toml").exists():
            raise RuntimeError("Archive de mise à jour invalide: pyproject.toml absent")
        for child in src.iterdir():
            if child.name in PRESERVE:
                continue
            dst = project_root / child.name
            if dst.exists():
                if dst.is_dir(): shutil.rmtree(dst)
                else: dst.unlink()
            if child.is_dir(): shutil.copytree(child, dst)
            else: shutil.copy2(child, dst)
    _reinstall(project_root)
    return "Mise à jour ZIP appliquée."


def _reinstall(project_root: Path):
    vpy = project_root / ".venv" / "bin" / "python"
    py = str(vpy if vpy.exists() else shutil.which("python3") or "python3")
    subprocess.run([py, "-m", "pip", "install", "-e", str(project_root)], check=True)
