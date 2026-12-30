#!/usr/bin/env python3
"""Mise à jour locale d'albert-vosk-loop depuis un ZIP de release.

Ne dépend que de la bibliothèque standard afin de rester utilisable même si le
venv/package installé est cassé.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

PRESERVE_TOP = {".env", ".venv", "sttloop-work", "audio", ".git", ".update-backups"}
EXPECTED_PROJECT = "albert-vosk-loop"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sidecar(archive: Path) -> None:
    sidecar = Path(str(archive) + ".sha256")
    if not sidecar.exists():
        return
    tokens = sidecar.read_text(encoding="utf-8", errors="replace").strip().split()
    if not tokens:
        raise RuntimeError(f"Fichier SHA256 vide: {sidecar}")
    expected = tokens[0].lower()
    actual = sha256_file(archive)
    if expected != actual:
        raise RuntimeError(f"SHA256 invalide: attendu {expected}, obtenu {actual}")
    print(f"SHA256 OK: {actual}")


def safe_extract(archive: Path, dest: Path) -> None:
    root = dest.resolve()
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            name = member.filename
            target = (dest / name).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError(f"Archive non sûre (path traversal): {name}")
            # Refuse aussi les liens symboliques UNIX dans le ZIP.
            mode = (member.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise RuntimeError(f"Archive non sûre (lien symbolique): {name}")
        z.extractall(dest)


def release_root(extract_dir: Path) -> Path:
    roots = [p for p in extract_dir.iterdir() if p.is_dir()]
    if len(roots) == 1 and (roots[0] / "pyproject.toml").exists():
        return roots[0]
    if (extract_dir / "pyproject.toml").exists():
        return extract_dir
    raise RuntimeError("ZIP invalide: pyproject.toml absent à la racine de la release")


def project_meta(root: Path) -> tuple[str, str]:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = data.get("project") or {}
    return str(project.get("name") or ""), str(project.get("version") or "")


def read_env_path(project_root: Path, key: str) -> Path | None:
    env = project_root / ".env"
    if not env.exists():
        return None
    for raw in env.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, value = line.split("=", 1)
        if k.strip() != key:
            continue
        value = value.strip().strip('"').strip("'")
        if not value or "$" in value:
            return None
        return Path(os.path.expanduser(value)).resolve()
    return None


def acquire_update_lock(project_root: Path):
    lock_path = project_root / ".update.lock"
    fh = lock_path.open("a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        fh.close()
        raise RuntimeError("Une autre mise à jour est déjà en cours") from exc
    return fh


def ensure_run_not_active(project_root: Path, force: bool) -> None:
    if force:
        return
    workspace = read_env_path(project_root, "STTLOOP_WORKSPACE")
    if workspace is None:
        return
    run_lock = workspace / ".run.lock"
    run_lock.parent.mkdir(parents=True, exist_ok=True)
    fh = run_lock.open("a+")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(
                f"sttloop run est actif sur {workspace}. Arrêtez-le avant la mise à jour "
                "(ou utilisez --force en connaissance de cause)."
            ) from exc
        finally:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        fh.close()


def copy_path(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, copy_function=shutil.copy2)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def remove_path(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def reinstall(project_root: Path) -> None:
    vpy = project_root / ".venv" / "bin" / "python"
    if not vpy.exists():
        print(".venv absent: code mis à jour, réinstallation Python ignorée.")
        return
    subprocess.run(
        [str(vpy), "-m", "pip", "install", "-e", str(project_root)],
        cwd=project_root,
        check=True,
    )


def update_from_zip(
    project_root: Path,
    archive: Path,
    *,
    no_reinstall: bool = False,
    force: bool = False,
) -> tuple[str, str]:
    project_root = project_root.resolve()
    archive = archive.expanduser().resolve()
    if not archive.is_file():
        raise RuntimeError(f"ZIP introuvable: {archive}")
    if not (project_root / "pyproject.toml").exists():
        raise RuntimeError(f"Répertoire projet invalide: {project_root}")

    current_name, current_version = project_meta(project_root)
    if current_name != EXPECTED_PROJECT:
        raise RuntimeError(f"Projet cible inattendu: {current_name!r}")

    verify_sidecar(archive)
    ensure_run_not_active(project_root, force)
    update_lock = acquire_update_lock(project_root)
    backup_root: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="sttloop-extract-") as td:
            extract_dir = Path(td)
            safe_extract(archive, extract_dir)
            src = release_root(extract_dir)
            new_name, new_version = project_meta(src)
            if new_name != EXPECTED_PROJECT:
                raise RuntimeError(f"Archive pour un autre projet: {new_name!r}")

            # Les éléments top-level présents dans la release sont les seuls gérés/remplacés.
            managed = [p.name for p in src.iterdir() if p.name not in PRESERVE_TOP]
            if not managed:
                raise RuntimeError("Archive vide ou sans fichiers gérés")

            backup_root = Path(tempfile.mkdtemp(prefix=".sttloop-update-backup-", dir=project_root.parent))
            existed: dict[str, bool] = {}
            for name in managed:
                dst = project_root / name
                existed[name] = dst.exists() or dst.is_symlink()
                if existed[name]:
                    copy_path(dst, backup_root / name)

            try:
                for name in managed:
                    src_item = src / name
                    dst = project_root / name
                    remove_path(dst)
                    copy_path(src_item, dst)

                # Les wrappers doivent rester directement exécutables après update.
                for rel in ("update-from-zip.sh", "update-from-zip.py", "train-if-needed.sh", "install.sh", "scripts/build_release.sh"):
                    p = project_root / rel
                    if p.exists():
                        p.chmod(p.stat().st_mode | 0o111)

                if not no_reinstall:
                    reinstall(project_root)
            except Exception:
                print("Échec de la mise à jour, rollback…", file=sys.stderr)
                for name in managed:
                    remove_path(project_root / name)
                    if existed.get(name):
                        copy_path(backup_root / name, project_root / name)
                if not no_reinstall:
                    try:
                        reinstall(project_root)
                    except Exception as rb_exc:
                        print(f"ATTENTION: réinstallation après rollback échouée: {rb_exc}", file=sys.stderr)
                raise

            shutil.rmtree(backup_root, ignore_errors=True)
            backup_root = None
            return current_version, new_version
    finally:
        if backup_root is not None:
            print(f"Sauvegarde conservée pour diagnostic: {backup_root}", file=sys.stderr)
        try:
            fcntl.flock(update_lock.fileno(), fcntl.LOCK_UN)
        finally:
            update_lock.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Met à jour le répertoire albert-vosk-loop depuis un ZIP de release local."
    )
    parser.add_argument("zip", type=Path, help="ZIP de release, ex. albert-vosk-loop-0.2.3.zip")
    parser.add_argument(
        "--project-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Répertoire projet à mettre à jour (défaut: répertoire contenant ce script)",
    )
    parser.add_argument("--no-reinstall", action="store_true", help="Ne lance pas pip install -e après copie")
    parser.add_argument("--force", action="store_true", help="Autorise l'update même si sttloop run semble actif")
    args = parser.parse_args()

    try:
        old, new = update_from_zip(
            args.project_dir,
            args.zip,
            no_reinstall=args.no_reinstall,
            force=args.force,
        )
    except Exception as exc:
        print(f"ERREUR: {exc}", file=sys.stderr)
        return 2
    print(f"Mise à jour appliquée: {old or '?'} -> {new or '?'}")
    print("Conservés: .env, .venv, données/corpus externes et fichiers utilisateur non gérés par la release.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
