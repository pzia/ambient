"""#192 : sauvegarde et restauration manuelles des données de production.

Distinction avec l'export (#135/#136) : un export est un diagnostic expurgé
pour le support ; une sauvegarde est une copie restaurable des données
utilisateur (base SQLite cohérente + audio local + manifeste avec
empreintes). La restauration refuse toute installation existante non vide,
exclut les secrets et désactive les consentements distants.
"""

import hashlib
import json
import sqlite3
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .store import root

BACKUP_VERSION = 1
# Catégories couvertes par la sauvegarde (#192).
CATEGORIES = [
    "database",  # transcript canonique, corrections, versions, jobs, LLM, templates
    "audio",  # extraits WAV locaux (volumes montés exclus, documentés)
]
# Consentements distants désactivés dans toute copie restaurée (#192).
REMOTE_CONSENTS = (
    "record",
    "allow_summary",
    "allow_stt",
    "allow_documents",
    "allow_diagnostic",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _local_audio(d: sqlite3.Connection) -> list[tuple[str, Path]]:
    """Assets audio stockés localement (volume vide = racine hot/), tous
    états confondus (pending compris, protégés contre la purge par #181).
    Les volumes montés (USB) sont exclus et documentés dans le manifeste."""
    items = []
    for row in d.execute("select id from assets where volume=''"):
        path = root() / "hot" / row["id"]
        if path.is_file() and not path.is_symlink():
            items.append((row["id"], path))
    return items


def _sanitized_snapshot() -> bytes:
    """Snapshot SQLite cohérent avec tous les consentements distants
    désactivés et le registre de providers vidé (#192)."""
    with sqlite3.connect(":memory:") as target:
        with sqlite3.connect(root() / "hot/db") as source:
            source.backup(target)
        value = target.execute("select value from config").fetchone()[0]
        config = json.loads(value)
        for key in REMOTE_CONSENTS:
            config[key] = False
        config["providers"] = []
        config["usage_provider"] = {}
        target.execute(
            "update config set value=?", (json.dumps(config),)
        )
        target.commit()
        return target.serialize()


def create_backup(target_zip: str | Path) -> dict[str, Any]:
    """#192 : crée une sauvegarde ZIP avec snapshot SQLite assaini, audio
    local et manifeste avec empreintes. Retourne le manifeste."""
    target_zip = Path(target_zip)
    with sqlite3.connect(root() / "hot/db") as d:
        d.row_factory = sqlite3.Row
        audio_items = _local_audio(d)
        counts = {
            "sessions": d.execute("select count(*) from sessions").fetchone()[0],
            "assets": d.execute("select count(*) from assets").fetchone()[0],
            "jobs": d.execute("select count(*) from jobs").fetchone()[0],
        }
        mounted_volumes = sorted(
            {
                r[0]
                for r in d.execute(
                    "select distinct volume from assets where volume<>''"
                )
            }
        )
    database = _sanitized_snapshot()
    manifest: dict[str, Any] = {
        "version": BACKUP_VERSION,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "categories": CATEGORIES,
        "counts": counts,
        "database_sha256": _sha256(database),
        "audio": [],
        "excluded": {
            "mounted_volumes": mounted_volumes,
            "secrets": "cles API stockees a part, jamais incluses",
            "remote_consents": "desactives dans la copie restauree",
        },
    }
    with zipfile.ZipFile(target_zip, "x", zipfile.ZIP_DEFLATED) as z:
        z.writestr("database", database)
        for aid, path in audio_items:
            data = path.read_bytes()
            manifest["audio"].append(
                {
                    "id": aid,
                    "path": f"audio/{aid}.wav",
                    "sha256": _sha256(data),
                }
            )
            z.writestr(f"audio/{aid}.wav", data)
        z.writestr(
            "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False)
        )
    return manifest


def restore_backup(zip_path: str | Path) -> dict[str, Any]:
    """#192 : restaure une sauvegarde sur une racine VIERGE.

    Refuse toute installation existante non vide (pas d'écrasement
    silencieux), vérifie les empreintes du manifeste et de la base, et
    restaure de façon atomique (fichier temporaire + rename). Les
    consentements distants sont désactivés dans la copie restaurée.
    Retourne le manifeste restauré.
    """
    zip_path = Path(zip_path)
    hot = root() / "hot"
    db_path = hot / "db"
    if hot.exists() and any(hot.iterdir()):
        raise FileExistsError(
            "La destination n'est pas vide : restauration refusée pour ne "
            "pas écraser une installation existante (#192)."
        )
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        if "database" not in names or "manifest.json" not in names:
            raise ValueError(
                "Sauvegarde invalide : database ou manifest.json manquant"
            )
        database = z.read("database")
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("version") != BACKUP_VERSION:
            raise ValueError(
                f"Version de sauvegarde non supportée : {manifest.get('version')}"
            )
        if _sha256(database) != manifest.get("database_sha256"):
            raise ValueError("Empreinte de la base SQLite non conforme")
        for entry in manifest.get("audio", []):
            if entry["path"] not in names:
                raise ValueError(
                    f"Fichier audio manquant dans la sauvegarde : {entry['path']}"
                )
            if _sha256(z.read(entry["path"])) != entry["sha256"]:
                raise ValueError(f"Empreinte audio non conforme : {entry['id']}")
        # Restauration atomique : fichier temporaire, vérification d'intégrité
        # SUR CE FICHIER, puis rename. En cas d'échec, le temporaire est
        # supprimé et la destination reste vierge (état récupérable #192).
        hot.mkdir(parents=True, exist_ok=True)
        tmp_db = hot / ".db.restore.tmp"
        try:
            with tmp_db.open("xb") as f:
                f.write(database)
            with sqlite3.connect(tmp_db) as check:
                integrity = check.execute("pragma quick_check").fetchone()[0]
                if integrity != "ok":
                    raise ValueError(f"Intégrité SQLite non conforme : {integrity}")
            tmp_db.replace(db_path)
        except Exception:
            tmp_db.unlink(missing_ok=True)
            raise
        for entry in manifest.get("audio", []):
            target = hot / entry["id"]
            with target.open("xb") as f:
                f.write(z.read(entry["path"]))
    return manifest
