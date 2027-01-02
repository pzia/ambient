"""Mise à jour Ambient : déploiement depuis sources Git (défaut) ou releases GitHub.

Canaux :
- ``git`` (défaut) : récupère les sources d'une revision GitHub (branche, tag ou SHA),
  les prépare dans un répertoire isolé, compile les composants nécessaires,
  récupère les modèles déclarés et déploie avec migrations SQLite transactionnelles.
- ``release`` : canal historique basé sur les releases GitHub (archives tar.gz).

Garanties :
- Verrou exclusif et reprise après interruption via journal ``.update-pending``.
- Snapshot SQLite cohérent avant toute migration, rollback code/environnement et
  migrations additives rétrocompatibles.
- Suspension de la capture et restauration de l'état initial des services.
- Mise à jour de l'extension GNOME Shell déjà installée, sans activation.
- Rétention des sauvegardes techniques bornée (3 versions max, 24h max).
"""

import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess as sp
import sys
import tarfile
import tempfile
import time
import tomllib
import uuid
from pathlib import Path

import httpx
from packaging.version import Version

from deploy import gnome_extension

from .store import SCHEMA_VERSION, db, migrate_to_current, root, settings

REPO = "pzia/ambient"
UNITS = ["ambient-api", "ambient-core"]

CHANNEL_GIT = "git"
CHANNEL_RELEASE = "release"

# Rétention des sauvegardes techniques d'update
MAX_TECH_BACKUPS = 3
MAX_TECH_BACKUP_AGE_HOURS = 24

# Préfixe des sauvegardes techniques (distinct des sauvegardes utilisateur)
TECH_BACKUP_PREFIX = "update-backup-"


def service_states() -> dict[str, bool]:
    """État actif initial de chaque unité (api, core)."""
    states: dict[str, bool] = {}
    for unit in UNITS:
        try:
            r = sp.run(
                ["systemctl", "--user", "is-active", unit],
                capture_output=True,
                timeout=10,
            )
            states[unit] = r.returncode == 0
        except (OSError, sp.SubprocessError):
            states[unit] = False
    return states


def capture_active() -> bool:
    """Vrai si l'enregistrement (capture) est actif dans la configuration."""
    with db() as d:
        return settings(d).record


def set_record(record: bool) -> None:
    """Active ou suspend l'enregistrement dans la configuration."""
    with db(write=True) as d:
        s = settings(d)
        s.record = record
        d.execute("update config set value=? where id=1", (s.model_dump_json(),))


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


_LAUNCHER_PYPATH_OLD = 'export PYTHONPATH="$(dirname "$(readlink -f "$0")")"'
_LAUNCHER_PYPATH_NEW = (
    'export PYTHONPATH="$(dirname "$(readlink -f "$0")")${PYTHONPATH:+:$PYTHONPATH}"'
)


def fix_launcher_pypath(launcher: Path) -> None:
    """Préserve le PYTHONPATH hérité dans un launcher copié.

    Sans cela, le launcher écrase PYTHONPATH et le Python du venv ne voit pas
    les bindings système nécessaires.
    """
    content = launcher.read_text()
    if _LAUNCHER_PYPATH_OLD not in content:
        return
    launcher.write_text(content.replace(_LAUNCHER_PYPATH_OLD, _LAUNCHER_PYPATH_NEW))


def journal(old, stage, activating):
    tmp = root() / ".update-writing"
    with tmp.open("w") as f:
        json.dump([str(old), str(stage), activating], f)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(root() / ".update-pending")
    sync_dir(root())


def complete():
    (root() / ".update-pending").unlink(missing_ok=True)
    sync_dir(root())


def recover():
    pending = root() / ".update-pending"
    if not pending.exists():
        return
    old_name, stage_name, activating = json.loads(pending.read_text())
    old, stage = Path(old_name), Path(stage_name)
    if (
        stage.parent != root() / "releases"
        or not stage.name.startswith("update-")
        or stage.is_symlink()
        or not old.is_dir()
        or old == stage
    ):
        raise RuntimeError("Journal de mise à jour invalide")
    if activating:
        system("stop", *UNITS)
        switch(old)
        system("start", *UNITS)
        system("is-active", *UNITS)
    if stage.exists():
        shutil.rmtree(stage)
        sync_dir(stage.parent)
    complete()


def prepare():
    stage = root() / "releases" / ("update-" + uuid.uuid4().hex)
    journal((root() / "current").resolve(strict=True), stage, False)
    stage.mkdir(mode=0o700)
    return stage


def switch(target):
    tmp = root() / ".next"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(target)
    tmp.replace(root() / "current")
    sync_dir(root())


def unpack(path, digest, stage):
    if digest != "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError("Empreinte invalide")
    with tarfile.open(path) as t:
        members = t.getmembers()
        if sum(x.size for x in members) > 300_000_000 or any(
            not (x.isfile() or x.isdir())
            or Path(x.name).is_absolute()
            or ".." in Path(x.name).parts
            for x in members
        ):
            raise ValueError("Archive invalide")
        t.extractall(stage, filter="data")


def system(*args):
    sp.run(["systemctl", "--user", *args], check=True, timeout=45)


def activate(stage, check, initial_states=None, initial_record=False):
    """Bascule atomique du lien current avec retour arrière.

    Sans ``initial_states``, comportement historique : tous les services sont
    redémarrés. Avec ``initial_states`` (état actif de chaque unité avant
    l'opération, ticket #49), la capture est suspendue avant l'arrêt des
    services, seuls les services initialement actifs sont redémarrés, l'api
    est remise arrêtée si elle l'était. ``initial_record`` restaure la capture
    avant le redémarrage de core. Seule une extension GNOME déjà installée
    est actualisée, une fois la bascule validée.
    """
    if initial_states is None:
        initial_states = {unit: True for unit in UNITS}
        manage_initial_state = False
    else:
        manage_initial_state = True
    old = (root() / "current").resolve(strict=True)
    sp.run(["sync", "-f", stage], check=True)
    journal(old, stage, True)
    if manage_initial_state and initial_record:
        set_record(False)
    system("stop", *UNITS)
    try:
        switch(stage)
        system("start", "ambient-api")
        check()
        if manage_initial_state:
            if initial_record:
                set_record(True)
            if initial_states.get("ambient-core", False):
                system("start", "ambient-core")
            if not initial_states.get("ambient-api", False):
                system("stop", "ambient-api")
            active_units = [u for u in UNITS if initial_states.get(u, False)]
            if active_units:
                system("is-active", *active_units)
        else:
            system("start", "ambient-core")
            system("is-active", *UNITS)
    except BaseException:
        system("stop", *UNITS)
        if manage_initial_state and initial_record:
            set_record(True)
        switch(old)
        if manage_initial_state:
            for unit in UNITS:
                if initial_states.get(unit, False):
                    system("start", unit)
        else:
            system("start", *UNITS)
        raise
    complete()
    # Optional desktop integration must not block a validated backend or run
    # GNOME commands (e.g. on a headless installation or a disabled extension).
    try:
        if gnome_extension.install_gnome_extension(stage, existing_only=True):
            print("Extension GNOME mise à jour. Reconnecter la session pour la recharger.")
    except (OSError, ValueError):
        print("Extension GNOME non actualisée. Vérifier son installation.", file=sys.stderr)


# ---------------------------------------------------------------------------
# Canal Git : déploiement depuis les sources
# ---------------------------------------------------------------------------


def resolve_git_ref(client: httpx.Client, ref: str | None) -> str:
    """Résout une revision GitHub (branche, tag ou SHA) en SHA complet.

    Sans ``ref``, utilise la branche par défaut du dépôt (``main``).
    """
    target = ref or "main"
    # SHA complet : utilisé directement
    if re.fullmatch(r"[0-9a-f]{40}", target):
        return target
    # Essaie d'abord comme branche, puis comme tag
    for kind in ("branches", "tags"):
        try:
            r = client.get(
                f"https://api.github.com/repos/{REPO}/{kind}/{target}"
            )
            if r.status_code == 200:
                return r.json()["commit"]["sha"]
        except httpx.HTTPError:
            pass
    # Dernier recours : recherche dans les commits de la branche par défaut
    r = client.get(f"https://api.github.com/repos/{REPO}/commits/{target}")
    r.raise_for_status()
    return r.json()["sha"]


def fetch_source_archive(
    client: httpx.Client, sha: str, dest: Path
) -> Path:
    """Télécharge l'archive tarball d'une revision GitHub dans ``dest``."""
    r = client.get(
        f"https://api.github.com/repos/{REPO}/tarball/{sha}",
        follow_redirects=True,
    )
    r.raise_for_status()
    path = dest / f"source-{sha[:12]}.tar.gz"
    path.write_bytes(r.content)
    return path


def safe_extract(path: Path, stage: Path) -> None:
    """Extrait une archive tarball en refusant path traversal et liens dangereux."""
    with tarfile.open(path) as t:
        members = t.getmembers()
        if sum(x.size for x in members) > 300_000_000 or any(
            not (x.isfile() or x.isdir())
            or Path(x.name).is_absolute()
            or ".." in Path(x.name).parts
            for x in members
        ):
            raise ValueError("Archive invalide")
        t.extractall(stage, filter="data")
    # GitHub tarball extrait dans un sous-répertoire : on le remonte
    entries = [e for e in stage.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        inner = entries[0]
        for child in inner.iterdir():
            shutil.move(str(child), stage / child.name)
        inner.rmdir()


def detect_component_changes(old: Path, new: Path) -> set[str]:
    """Détecte les composants modifiés entre l'installation et la nouvelle source.

    Retourne un ensemble parmi : ``frontend``, ``backend``, ``deploy``, ``contracts``.
    """
    changed = set()
    comparisons = {
        "frontend": ("frontend/src", "frontend/package.json", "frontend/package-lock.json"),
        "backend": ("ambient", "pyproject.toml", "uv.lock"),
        "deploy": ("deploy",),
        "contracts": ("contracts",),
    }
    for component, paths in comparisons.items():
        for rel in paths:
            old_p = old / rel
            new_p = new / rel
            if old_p.is_dir() and new_p.is_dir():
                if not dirs_equal(old_p, new_p):
                    changed.add(component)
                    break
            elif old_p.is_file() and new_p.is_file():
                if old_p.read_bytes() != new_p.read_bytes():
                    changed.add(component)
                    break
            elif old_p.exists() != new_p.exists():
                changed.add(component)
                break
    return changed


def dirs_equal(a: Path, b: Path) -> bool:
    """Compare deux répertoires récursivement (noms et contenus)."""
    try:
        names_a = sorted(p.name for p in a.iterdir() if p.name != "__pycache__")
        names_b = sorted(p.name for p in b.iterdir() if p.name != "__pycache__")
    except OSError:
        return False
    if names_a != names_b:
        return False
    for name in names_a:
        pa, pb = a / name, b / name
        if pa.is_dir() and pb.is_dir():
            if not dirs_equal(pa, pb):
                return False
        elif pa.is_file() and pb.is_file():
            if pa.read_bytes() != pb.read_bytes():
                return False
        else:
            return False
    return True


def build_frontend(stage: Path) -> None:
    """Compile le frontend directement dans le stage.

    Les sources Git n'incluent pas ``frontend/dist`` : on installe les
    dépendances et on build dans le stage, sans copier ni supprimer de
    sources.
    """
    frontend = stage / "frontend"
    if not (frontend / "package.json").is_file():
        return
    env = dict(os.environ)
    sp.run(["npm", "ci"], cwd=frontend, check=True, env=env)
    sp.run(["npm", "run", "build"], cwd=frontend, check=True, env=env)


def load_model_manifest(source: Path) -> list[dict]:
    """Charge le manifeste des modèles déclarés par la source.

    Cherche ``models/manifest.json`` à la racine de la source.
    Retourne une liste de déclarations : {name, url, sha256, license, version}.
    """
    manifest_path = source / "models" / "manifest.json"
    if not manifest_path.is_file():
        return []
    data = json.loads(manifest_path.read_text())
    models = data.get("models", [])
    for m in models:
        for key in ("name", "url", "sha256"):
            if key not in m:
                raise ValueError(f"Manifeste modèle incomplet : manque {key}")
    return models


def fetch_models(client: httpx.Client, models: list[dict], models_dir: Path) -> None:
    """Télécharge les modèles déclarés avec vérification checksum et licence."""
    models_dir.mkdir(parents=True, exist_ok=True)
    for m in models:
        name = m["name"]
        url = m["url"]
        expected_sha = m["sha256"]
        license_name = m.get("license", "")
        dest = models_dir / name
        if dest.exists():
            actual = hashlib.sha256(dest.read_bytes()).hexdigest()
            if actual == expected_sha:
                continue  # déjà présent et valide
        r = client.get(url, follow_redirects=True)
        r.raise_for_status()
        data = r.content
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_sha:
            raise ValueError(f"Checksum invalide pour le modèle {name}")
        tmp = models_dir / f".{name}.tmp"
        tmp.write_bytes(data)
        os.chmod(tmp, 0o600)
        tmp.replace(dest)
        # Écrit la notice de licence à côté du modèle
        if license_name:
            (models_dir / f"LICENSE.{name}").write_text(license_name + "\n")


def snapshot_database(snapshot_path: Path, live_db: Path | None = None) -> None:
    """Crée un snapshot SQLite cohérent de la base live."""
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(live_db or root() / "hot/db") as live:
        with sqlite3.connect(snapshot_path) as snap:
            live.backup(snap)


def _norm_sql(sql: str) -> str:
    """Normalise le SQL stocké (#186) : ALTER TABLE ADD COLUMN réécrit le SQL
    avec un espace après la virgule là où un CREATE neuf n'en a pas. La
    comparaison ignore les espaces autour des ponctuateurs."""
    return re.sub(r"\s*([,()])\s*", r"\1", sql)


def _schema_objects(d: sqlite3.Connection) -> dict[tuple[str, str], str]:
    rows = d.execute(
        "select type,name,sql from sqlite_master where sql is not null"
    ).fetchall()
    return {(row[0], row[1]): _norm_sql(row[2]) for row in rows}


def schema_objects(db_path: Path) -> dict[tuple[str, str], str]:
    """Retourne les objets SQLite indexés par ``(type, nom)``."""
    with sqlite3.connect(db_path) as d:
        return _schema_objects(d)


def compare_schemas(db_a: Path, db_b: Path) -> bool:
    """Compare les schémas SQLite (sqlite_master) de deux bases."""
    return schema_objects(db_a) == schema_objects(db_b)


def get_user_version(db_path: Path) -> int:
    with sqlite3.connect(db_path) as d:
        return d.execute("pragma user_version").fetchone()[0]


def additive_schema_statements(live_db: Path, source_db: Path) -> list[str]:
    """Retourne les ajouts de tables/index, refuse toute autre évolution."""
    live = schema_objects(live_db)
    source = schema_objects(source_db)
    for (object_type, name), sql in live.items():
        key = (object_type, name)
        if key not in source:
            raise RuntimeError(f"Objet live absent de la source : {name}")
        if source[key] != sql:
            raise RuntimeError(f"Modification du schéma refusée : {name}")

    missing = [(key, sql) for key, sql in source.items() if key not in live]
    unsupported = [
        name
        for (object_type, name), sql in missing
        if object_type not in {"table", "index"}
        or sql.lstrip().upper().startswith("CREATE VIRTUAL TABLE")
    ]
    if unsupported:
        raise RuntimeError(
            "Ajout de schéma non supporté : " + ", ".join(sorted(unsupported))
        )

    order = {"table": 0, "index": 1}
    missing.sort(key=lambda item: (order[item[0][0]], item[0][1]))
    return [sql for _, sql in missing]


def migration_deleguee_au_stage(source_db: Path) -> bool:
    """Vrai si le code installé est plus ancien que le schéma source (#243).

    Dans ce cas la migration doit être exécutée par le code du stage, qui
    connaît le schéma déployé : sinon l'updater installé refuserait la source
    et ne pourrait jamais installer la release capable de migrer
    (interblocage constaté sur poste réel, cf. #142).
    """
    return SCHEMA_VERSION < get_user_version(source_db)


def run_schema_migrations(
    live_db: Path, source_db: Path, snapshot_path: Path
) -> bool:
    """Applique transactionnellement les migrations de schéma.

    - Si ``live`` est d'une version antérieure à ``source`` (#186), la
      migration de version est jouée via ``store.migrate_to_current``
      (transactionnelle, idempotente).
    - Les ajouts de tables et d'index restants sont appliqués dans tous les
      cas (#142), y compris après une migration de version : une base
      installée avant un ajout additif (ex. ``workers``) doit pouvoir
      rejoindre une source plus récente. Les objets existants doivent être
      strictement identiques (texte normalisé). Les ajouts sont
      rétrocompatibles : en cas de rollback du code, l'ancienne version
      ignore les nouvelles tables et index vides.
    Retourne ``True`` si une migration a été appliquée, ``False`` si les
    schémas étaient déjà identiques.
    """
    source_version = get_user_version(source_db)
    live_version = get_user_version(live_db)
    if source_version > SCHEMA_VERSION or live_version > source_version:
        raise RuntimeError(
            f"Migration non compatible : live={live_version}, source={source_version}"
        )
    snapshot_database(snapshot_path, live_db)
    migrated = False
    if live_version < source_version:
        # #186 : migration de version (ex. v1 → v2) sur la base live.
        with sqlite3.connect(live_db) as d:
            migrate_to_current(d)
        if get_user_version(live_db) != source_version:
            raise RuntimeError("Version différente après migration de version")
        migrated = True
    # #142 : ajouts additifs restants, y compris après une migration de
    # version — sans cela, une base antérieure à un ajout additif (ex.
    # workers) ne peut plus être mise à jour vers une source plus récente.
    statements = additive_schema_statements(live_db, source_db)
    if not statements:
        if not compare_schemas(live_db, source_db):
            raise RuntimeError("Schéma différent non supporté")
        return migrated

    with sqlite3.connect(live_db) as d:
        try:
            d.execute("begin immediate")
            for statement in statements:
                d.execute(statement)
            if _schema_objects(d) != schema_objects(source_db):
                raise RuntimeError("Schéma différent après migration")
            if d.execute("pragma integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Intégrité SQLite invalide après migration")
            d.commit()
        except BaseException:
            d.rollback()
            raise
    return True


def tech_backups_dir() -> Path:
    return root() / "backups" / "technical"


def create_tech_backup(label: str) -> Path:
    """Crée une sauvegarde technique d'update (SQLite + version).

    Distincte des sauvegardes utilisateur (``ambient backup``).
    """
    dest_dir = tech_backups_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup_path = dest_dir / f"{TECH_BACKUP_PREFIX}{label}-{timestamp}.zip"
    # Utilise la commande backup existante via un appel interne SQLite
    import zipfile

    with (
        sqlite3.connect(root() / "hot/db") as d,
        zipfile.ZipFile(backup_path, "x", zipfile.ZIP_DEFLATED) as z,
    ):
        with sqlite3.connect(":memory:") as target:
            d.backup(target)
            target.execute(
                """update config set value=json_set(value,'$.record',json('false'),'$.allow_summary',json('false'),'$.allow_stt',json('false'))"""
            )
            target.commit()
            data = target.serialize()
            z.writestr("database", data)
            z.writestr("sha256", hashlib.sha256(data).hexdigest())
    sync_dir(backup_path.parent)
    return backup_path


def enforce_tech_backup_retention(keep_snapshot: Path | None = None) -> None:
    """Bornee la rétention des sauvegardes techniques.

    - Maximum ``MAX_TECH_BACKUPS`` versions antérieures.
    - Maximum ``MAX_TECH_BACKUP_AGE_HOURS`` heures d'âge.
    - Ne jamais supprimer ``keep_snapshot`` (snapshot nécessaire au rollback en cours).
    - Ne jamais toucher aux sauvegardes utilisateur.
    """
    backup_dir = tech_backups_dir()
    if not backup_dir.is_dir():
        return
    now = time.time()
    max_age = MAX_TECH_BACKUP_AGE_HOURS * 3600
    backups = sorted(
        (p for p in backup_dir.glob(f"{TECH_BACKUP_PREFIX}*.zip")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    # Indique quels backups garder : les N plus récents ET ceux de moins de 24h
    kept = set()
    for i, b in enumerate(backups):
        if i < MAX_TECH_BACKUPS and (now - b.stat().st_mtime) <= max_age:
            kept.add(b)
    if keep_snapshot is not None:
        kept.add(keep_snapshot)
    for b in backups:
        if b not in kept:
            b.unlink()
    if backups:
        sync_dir(backup_dir)


# ---------------------------------------------------------------------------
# Canal Release : déploiement depuis les releases GitHub (historique)
# ---------------------------------------------------------------------------


def update_from_release(client: httpx.Client, prerelease: bool) -> None:
    """Canal historique : télécharge une release GitHub et la déploie."""
    releases = (
        client.get(f"https://api.github.com/repos/{REPO}/releases")
        .raise_for_status()
        .json()
    )
    latest = max(
        (r for r in releases if not r["draft"] and (prerelease or not r["prerelease"])),
        key=lambda r: Version(r["tag_name"]),
        default=None,
    )
    current = tomllib.loads((root() / "current/pyproject.toml").read_text())[
        "project"
    ]["version"]
    if not latest or Version(latest["tag_name"]) <= Version(current):
        print("Aucune mise à jour")
        return
    asset = next(
        a for a in latest["assets"] if a["name"] == "ambient-linux-x86_64.tar.gz"
    )
    if (
        shutil.disk_usage(root()).free < 1_000_000_000
        or asset["size"] > 100_000_000
    ):
        raise OSError
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / asset["name"]
        path.write_bytes(
            client.get(asset["browser_download_url"], follow_redirects=True)
            .raise_for_status()
            .content
        )
        sp.run(
            [
                "gh",
                "attestation",
                "verify",
                path,
                "--repo",
                REPO,
                "--signer-workflow",
                REPO + "/.github/workflows/release.yml",
            ],
            check=True,
        )
        stage = prepare()
        unpack(path, asset["digest"], stage)
        version = tomllib.loads((stage / "pyproject.toml").read_text())["project"][
            "version"
        ]
        if Version(version) != Version(latest["tag_name"]):
            raise ValueError
        sp.run(
            ["uv", "sync", "--frozen", "--no-dev", "--no-install-project"],
            cwd=stage,
            check=True,
        )
        shutil.copy2(root() / "current/launcher", stage)
        fix_launcher_pypath(stage / "launcher")
        env = dict(os.environ, XDG_DATA_HOME=folder)
        sp.run([stage / "launcher", "setup"], env=env, check=True)
        if not (stage / "frontend/dist/index.html").is_file():
            raise ValueError
        with db() as d:
            if d.execute("pragma user_version").fetchone()[0] != 1:
                raise ValueError

        with sqlite3.connect(Path(folder) / "ambient/hot/db") as d2:
            if d2.execute("pragma user_version").fetchone()[0] != 1:
                raise ValueError("Migration non compatible")

        def check():
            for _ in range(25):
                try:
                    r = client.get(
                        "http://127.0.0.1:8765/api/v1/status",
                        headers={
                            "Authorization": "Bearer "
                            + (root() / "hot/token").read_text()
                        },
                        timeout=2,
                    )
                    if Version(r.raise_for_status().json()["version"]) == Version(
                        version
                    ):
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
            raise RuntimeError("Validation API impossible")

        # No writes to the live schema in this channel. Exercise setup on a
        # disposable SQLite snapshot and reject even an unversioned schema change.
        with (
            sqlite3.connect(Path(folder) / "ambient/hot/db") as snapshot,
            sqlite3.connect(root() / "hot/db") as live,
        ):
            schema = (
                "select name,sql from sqlite_master where sql is not null order by name"
            )
            if snapshot.execute(schema).fetchall() != live.execute(schema).fetchall():
                raise RuntimeError("Schéma différent")
            live.backup(snapshot)
        sp.run([stage / "launcher", "setup"], env=env, check=True)
        sp.run(
            [stage / "launcher", "doctor", "--deep"],
            env=env,
            check=True,
            stdout=sp.DEVNULL,
        )
        for unit in UNITS:
            system("is-active", unit)
        activate(stage, check)


# ---------------------------------------------------------------------------
# Canal Git : déploiement depuis les sources (nouveau défaut)
# ---------------------------------------------------------------------------


def deployment_decision(
    new_version: str, old_version: str, installed_rev: str | None, target_sha: str
) -> str:
    """Décide si une revision source doit être déployée.

    Retourne ``downgrade`` (version strictement inférieure, refusée),
    ``up-to-date`` (même version et même revision, rien à faire) ou
    ``deploy``. La comparaison par revision permet de déployer de nouveaux
    commits même quand la version du projet n'a pas changé entre deux merges.
    """
    if Version(new_version) < Version(old_version):
        return "downgrade"
    if Version(new_version) == Version(old_version) and installed_rev == target_sha:
        return "up-to-date"
    return "deploy"


def update_from_git(
    client: httpx.Client, ref: str | None
) -> None:
    """Déploie depuis les sources GitHub d'une revision (défaut : ``main``).

    Étapes :
    1. Résout la revision en SHA complet.
    2. Télécharge l'archive tarball des sources dans un répertoire temporaire.
    3. Prépare un stage isolé et en extrait le contenu.
    4. Détecte les composants modifiés et compile uniquement ceux nécessaires.
    5. Récupère les modèles déclarés par la source (versions, checksums, licences).
    6. Crée une sauvegarde technique et un snapshot SQLite.
    7. Vérifie la compatibilité du schéma SQLite.
    8. Suspend la capture au démarrage, arrête les services nécessaires,
       bascule, restaure l'état initial des services.
    9. Applique la rétention des sauvegardes techniques.
    """
    if (
        platform.machine() != "x86_64"
        or platform.freedesktop_os_release().get("VERSION_ID") != "26.04"
    ):
        raise RuntimeError("Ubuntu 26.04 x86_64 requis")
    with (root() / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recover()
        old = (root() / "current").resolve(strict=True)
        old_version = tomllib.loads((old / "pyproject.toml").read_text())["project"][
            "version"
        ]

        # État initial des services et de la capture (ticket #49)
        initial_states = service_states()
        initial_record = capture_active()
        try:
            # Suspendre la capture avant toute modification pour figer les données
            if initial_record:
                set_record(False)

            # 1. Résoudre la revision
            sha = resolve_git_ref(client, ref)

            with tempfile.TemporaryDirectory() as folder:
                folder_path = Path(folder)

                # 2. Télécharger l'archive sources
                archive = fetch_source_archive(client, sha, folder_path)

                # 3. Préparer le stage isolé
                stage = prepare()
                safe_extract(archive, stage)

                try:
                    new_version = tomllib.loads(
                        (stage / "pyproject.toml").read_text()
                    )["project"]["version"]
                    rev_file = old / ".source-rev"
                    installed_rev = (
                        rev_file.read_text().strip() if rev_file.is_file() else None
                    )
                    decision = deployment_decision(
                        new_version, old_version, installed_rev, sha
                    )
                    if decision == "downgrade":
                        print(f"Rétrogradation refusée : {new_version} < {old_version}")
                        recover()
                        return
                    if decision == "up-to-date":
                        print(f"Déjà à jour : {new_version} ({sha[:12]})")
                        recover()
                        return
                    # Trace la revision déployée pour les prochains updates
                    (stage / ".source-rev").write_text(sha + "\n")

                    # 4. Détecter les composants modifiés et compiler si nécessaire
                    changed = detect_component_changes(old, stage)
                    if "frontend" in changed or not (
                        stage / "frontend/dist/index.html"
                    ).is_file():
                        build_frontend(stage)
                    # Backend : uv sync dans le stage
                    sp.run(
                        ["uv", "sync", "--frozen", "--no-dev", "--no-install-project"],
                        cwd=stage,
                        check=True,
                    )
                    # Conserver le launcher de l'installation existante
                    shutil.copy2(root() / "current/launcher", stage)
                    fix_launcher_pypath(stage / "launcher")

                    # 5. Récupérer les modèles déclarés par la source
                    models = load_model_manifest(stage)
                    if models:
                        models_dir = root() / "models"
                        fetch_models(client, models, models_dir)

                    # 6. Sauvegarde technique + snapshot SQLite avant migration
                    create_tech_backup(f"before-{old_version}")
                    snapshot_path = folder_path / "schema-snapshot.db"

                    # 7. Vérifier la compatibilité du schéma SQLite
                    # Crée une base de référence depuis la source pour comparaison
                    env = dict(os.environ, XDG_DATA_HOME=folder)
                    sp.run([stage / "launcher", "setup"], env=env, check=True)
                    source_db = folder_path / "ambient/hot/db"
                    if migration_deleguee_au_stage(source_db):
                        # #243 : le code installé ne connaît pas le schéma
                        # source — la migration est déléguée au code du stage
                        # via sa commande interne `migrate`. Une erreur du
                        # sous-processus propage CalledProcessError et le
                        # rollback existant (recover) s'applique.
                        sp.run(
                            [
                                stage / "launcher",
                                "migrate",
                                "--live",
                                str(root() / "hot/db"),
                                "--source",
                                str(source_db),
                                "--snapshot",
                                str(snapshot_path),
                            ],
                            check=True,
                        )
                    else:
                        run_schema_migrations(
                            root() / "hot/db", source_db, snapshot_path
                        )

                    if not (stage / "frontend/dist/index.html").is_file():
                        raise ValueError("Frontend non compilé")

                    # Vérifications pre-deploiement
                    sp.run(
                        [stage / "launcher", "doctor", "--deep"],
                        env=env,
                        check=True,
                        stdout=sp.DEVNULL,
                    )

                    def check():
                        for _ in range(25):
                            try:
                                r = client.get(
                                    "http://127.0.0.1:8765/api/v1/status",
                                    headers={
                                        "Authorization": "Bearer "
                                        + (root() / "hot/token").read_text()
                                    },
                                    timeout=2,
                                )
                                if Version(
                                    r.raise_for_status().json()["version"]
                                ) == Version(new_version):
                                    return
                            except httpx.HTTPError:
                                pass
                            time.sleep(0.5)
                        raise RuntimeError("Validation API impossible")

                    # 8. Arrêter les services, basculer, restaurer l'état initial
                    activate(
                        stage,
                        check,
                        initial_states=initial_states,
                        initial_record=initial_record,
                    )

                    # 9. Rétention des sauvegardes techniques (après succès)
                    enforce_tech_backup_retention(keep_snapshot=snapshot_path)
                    print(
                        f"Mise à jour appliquée : {old_version} → {new_version} (ref: {sha[:12]})"
                    )
                except BaseException:
                    recover()
                    raise
        finally:
            # Restaurer l'état initial de la capture (idempotent)
            if initial_record:
                set_record(True)


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------


def update(
    ref: str | None = None,
    channel: str = CHANNEL_GIT,
    prerelease: bool = False,
) -> None:
    """Met à jour Ambient.

    Parameters
    ----------
    ref:
        Revision GitHub à déployer (SHA, branche ou tag). Défaut : ``main``.
        Ignoré si ``channel`` est ``release``.
    channel:
        ``git`` (défaut) pour déploiement depuis les sources,
        ``release`` pour l'ancien canal based sur les releases GitHub.
    prerelease:
        Autorise les prereleases quand ``channel`` est ``release``.
    """
    with httpx.Client(timeout=60, trust_env=False) as client:
        if channel == CHANNEL_RELEASE:
            update_from_release(client, prerelease)
        elif channel == CHANNEL_GIT:
            update_from_git(client, ref)
        else:
            raise ValueError(f"Canal inconnu : {channel}")
