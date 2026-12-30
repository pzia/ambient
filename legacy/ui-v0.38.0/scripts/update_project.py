#!/usr/bin/env python3
"""Met à jour ce projet depuis un nouveau ZIP *-project.zip, build et déploie.

Le nouveau projet est contrôlé dans un staging avant toute modification. La
bascule remplace ensuite les éléments gérés *dans* le répertoire projet sans
remplacer le répertoire racine lui-même : le shell appelant conserve donc un
cwd valide. Un backup des éléments remplacés permet le rollback si le
déploiement échoue.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
PROJECT_NAME = "ambient-transcriber-ui"
DEFAULT_TARGET = Path(os.environ.get("AMBIENT_UI_TARGET", "~/.local/share/ambient-transcriber/ui")).expanduser()
PRESERVED_TOP = {".git", ".env", ".env.local", "local"}


from project_utils import fail, safe_extract_zip


def detect_project_root(extracted: Path) -> Path:
    candidates: list[Path] = []
    for package in extracted.rglob("package.json"):
        try:
            data = json.loads(package.read_text(encoding="utf-8"))
        except Exception:
            continue
        base = package.parent
        if (
            data.get("name") == PROJECT_NAME
            and (base / "src").is_dir()
            and (base / "scripts" / "build.mjs").is_file()
            and (base / "scripts" / "install_ui_release.py").is_file()
        ):
            candidates.append(base)
    if len(candidates) != 1:
        fail(f"ZIP projet invalide: une racine {PROJECT_NAME!r} attendue, trouvé {len(candidates)}")
    return candidates[0]


def version_of(project: Path) -> str:
    try:
        package = json.loads((project / "package.json").read_text(encoding="utf-8"))
        version = str(package["version"]).strip()
    except Exception as exc:
        fail(f"package.json invalide dans {project}: {exc}")
    if not version or "/" in version or ".." in version:
        fail(f"version projet invalide: {version!r}")
    return version


def version_tuple(version: str) -> tuple[int, int, int] | None:
    core = version.split("-", 1)[0]
    parts = core.split(".")
    if len(parts) != 3:
        return None
    try:
        return tuple(int(part) for part in parts)  # type: ignore[return-value]
    except ValueError:
        return None


def merge_release_history(current: Path, staged: Path) -> None:
    """Conserve les anciennes archives de release dans le projet entrant."""
    old_releases = current / "releases"
    new_releases = staged / "releases"
    if old_releases.is_dir():
        new_releases.mkdir(parents=True, exist_ok=True)
        for item in old_releases.iterdir():
            target = new_releases / item.name
            if target.exists():
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.copytree(item, target, symlinks=True)
            elif item.is_file():
                shutil.copy2(item, target)


def run(cmd: list[str], cwd: Path) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def swap_contents(staged: Path, backup: Path) -> list[str]:
    """Remplace les entrées distribuées sans remplacer ROOT lui-même."""
    backup.mkdir(parents=True, exist_ok=False)
    moved: list[str] = []
    try:
        for incoming in list(staged.iterdir()):
            name = incoming.name
            if name in PRESERVED_TOP:
                continue
            current = ROOT / name
            old = backup / name
            old_moved = False
            if current.exists() or current.is_symlink():
                current.replace(old)
                old_moved = True
            try:
                incoming.replace(current)
            except BaseException:
                if old_moved and old.exists():
                    old.replace(current)
                raise
            moved.append(name)
        return moved
    except BaseException:
        rollback_contents(backup, moved)
        raise


def rollback_contents(backup: Path, moved: list[str]) -> None:
    failed = ROOT.parent / f".{ROOT.name}.failed-content-{os.getpid()}"
    shutil.rmtree(failed, ignore_errors=True)
    failed.mkdir(parents=True, exist_ok=True)
    try:
        for name in reversed(moved):
            current = ROOT / name
            if current.exists() or current.is_symlink():
                current.replace(failed / name)
            old = backup / name
            if old.exists() or old.is_symlink():
                old.replace(current)
    finally:
        shutil.rmtree(failed, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Met à jour le projet courant depuis un ZIP projet, build puis déploie la release."
    )
    parser.add_argument("zip", type=Path, help="ambient-transcriber-ui-vX.Y.Z-project.zip")
    parser.add_argument(
        "--target",
        type=Path,
        default=DEFAULT_TARGET,
        help="répertoire de déploiement UI (défaut: %(default)s ou AMBIENT_UI_TARGET)",
    )
    parser.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="autorise explicitement l'installation d'une version inférieure",
    )
    parser.add_argument(
        "--keep-backup",
        action="store_true",
        help="conserve le backup des éléments projet remplacés après succès",
    )
    args = parser.parse_args()

    zip_path = args.zip.expanduser().resolve()
    deploy_target = args.target.expanduser().resolve()
    if not zip_path.is_file():
        fail(f"ZIP introuvable: {zip_path}")

    current_version = version_of(ROOT)
    parent = ROOT.parent
    stage_holder = Path(tempfile.mkdtemp(prefix=f".{ROOT.name}.incoming-", dir=parent))
    backup = parent / f".{ROOT.name}.backup-content-{os.getpid()}"
    staged_root: Path | None = None
    swapped_names: list[str] = []

    try:
        safe_extract_zip(zip_path, stage_holder)
        source = detect_project_root(stage_holder)
        incoming_version = version_of(source)
        current_tuple = version_tuple(current_version)
        incoming_tuple = version_tuple(incoming_version)
        if (
            current_tuple is not None
            and incoming_tuple is not None
            and incoming_tuple < current_tuple
            and not args.allow_downgrade
        ):
            fail(
                f"downgrade refusé: {current_version} -> {incoming_version}. "
                "Utilisez --allow-downgrade pour forcer."
            )

        staged_root = parent / f".{ROOT.name}.stage-{os.getpid()}"
        if staged_root.exists():
            shutil.rmtree(staged_root)
        source.replace(staged_root)
        merge_release_history(ROOT, staged_root)

        print(f"Validation du projet entrant {incoming_version}…")
        run(["npm", "run", "check"], staged_root)
        run([sys.executable, "scripts/package_release.py"], staged_root)
        release_zip = staged_root / "releases" / f"ambient-transcriber-ui-v{incoming_version}.zip"
        if not release_zip.is_file():
            fail(f"release attendue absente après packaging: {release_zip}")

        shutil.rmtree(backup, ignore_errors=True)
        print(f"Bascule du contenu projet {current_version} -> {incoming_version}…")
        swapped_names = swap_contents(staged_root, backup)

        deployed_zip = ROOT / "releases" / release_zip.name
        print(f"Déploiement de {deployed_zip.name} vers {deploy_target}…")
        run(
            [
                sys.executable,
                "scripts/install_ui_release.py",
                str(deployed_zip),
                "--target",
                str(deploy_target),
                "--reuse-existing",
            ],
            ROOT,
        )

        if args.keep_backup:
            print(f"Backup conservé: {backup}")
        else:
            shutil.rmtree(backup, ignore_errors=True)
        print(f"OK — projet {incoming_version} installé, buildé et déployé.")
        print(f"Projet: {ROOT}")
        print(f"UI: {deploy_target / 'current'}")

    except subprocess.CalledProcessError as exc:
        if swapped_names and backup.exists():
            try:
                rollback_contents(backup, swapped_names)
                print(f"Projet restauré en {current_version} après échec.", file=sys.stderr)
            except Exception as rollback_exc:
                print(f"ERREUR CRITIQUE pendant le rollback: {rollback_exc}", file=sys.stderr)
        fail(f"commande en échec ({exc.returncode}): {' '.join(map(str, exc.cmd))}", exc.returncode or 2)
    except BaseException:
        if swapped_names and backup.exists():
            try:
                rollback_contents(backup, swapped_names)
                print(f"Projet restauré en {current_version} après échec.", file=sys.stderr)
            except Exception as rollback_exc:
                print(f"ERREUR CRITIQUE pendant le rollback: {rollback_exc}", file=sys.stderr)
        raise
    finally:
        shutil.rmtree(stage_holder, ignore_errors=True)
        if staged_root is not None:
            shutil.rmtree(staged_root, ignore_errors=True)
        if not args.keep_backup:
            shutil.rmtree(backup, ignore_errors=True)


if __name__ == "__main__":
    main()
