"""Install Ambient's optional Shell extension without changing GNOME preferences."""

import json
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

GNOME_EXT_NAME = "ambient-applet@ambient"


def gnome_extensions_dir() -> Path:
    xdg = Path(os.getenv("XDG_DATA_HOME", ""))
    base = xdg if xdg.is_absolute() else Path.home() / ".local/share"
    return base / "gnome-shell/extensions"


def has_gnome_extension(release: Path) -> bool:
    return (release / "gnome-extension" / GNOME_EXT_NAME / "extension.js").is_file()


def _validate(folder: Path) -> None:
    for name in ("extension.js", "metadata.json"):
        if (folder / name).is_symlink() or not (folder / name).is_file():
            raise ValueError("Extension GNOME incomplète")
    metadata = json.loads((folder / "metadata.json").read_text())
    if not isinstance(metadata, dict) or metadata.get("uuid") != GNOME_EXT_NAME:
        raise ValueError("Identifiant GNOME inattendu")


def _unchanged(src: Path, dst: Path) -> bool:
    # Preserve any local additions in a backup when the installation differs.
    old = {p.relative_to(dst) for p in dst.rglob("*")}
    if old != {p.relative_to(src) for p in src.rglob("*")}:
        return False
    for rel in old:
        source, target = src / rel, dst / rel
        if target.is_symlink() or source.is_dir() != target.is_dir():
            return False
        if source.is_file() and (
            not target.is_file() or source.read_bytes() != target.read_bytes()
        ):
            return False
    return True


def install_gnome_extension(release: Path, *, existing_only: bool = False) -> bool:
    """Stage a complete copy before replacing a known installation, keeping the old one."""
    src = release / "gnome-extension" / GNOME_EXT_NAME
    dst = gnome_extensions_dir() / GNOME_EXT_NAME
    if existing_only and not dst.exists():
        return False
    if not has_gnome_extension(release):
        return False
    if any(p.is_symlink() for p in (src.parent, src, dst.parent.parent, dst.parent, dst)):
        raise ValueError("Chemin GNOME redirigé")
    if any(p.is_symlink() for p in src.rglob("*")):
        raise ValueError("Lien dans les sources GNOME")
    _validate(src)
    if dst.exists():
        _validate(dst)
        if _unchanged(src, dst):
            return True
    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # GNOME scans extensions/ at login. Keep staging and backups outside it.
    shell = dst.parent.parent
    with tempfile.TemporaryDirectory(dir=shell, prefix=".ambient-") as tmp:
        staged = Path(tmp) / GNOME_EXT_NAME
        shutil.copytree(src, staged)
        _validate(staged)
        previous = shell / f"{GNOME_EXT_NAME}.bak.{uuid.uuid4().hex}"
        if dst.exists():
            dst.rename(previous)
        try:
            staged.rename(dst)
        except BaseException:
            if previous.exists():
                previous.rename(dst)
            raise
    return True


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if not install_gnome_extension(Path(__file__).resolve().parents[1]):
            sys.exit("Sources de l’extension GNOME introuvables")
    except (OSError, ValueError):
        sys.exit("Installation GNOME impossible. Vérifier les fichiers, liens et droits.")
    print("Extension installée. Les préférences GNOME sont inchangées.")
    print("Après reconnexion, activation volontaire avec la commande suivante.")
    print(f"gnome-extensions enable {GNOME_EXT_NAME}")
