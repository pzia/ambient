from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

from .api_version import API_VERSION
from .util import default_install_root, sha256_file

UI_NAME = "ambient-transcriber-ui"
UI_SCHEMA_VERSION = 1
UI_ROOT_DIRNAME = "ui"
MAX_UI_FILES = 20_000
MAX_UI_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?$")
_FINGERPRINT_RE = re.compile(r"(?:[.-])([A-Za-z0-9_-]{8,})(?=\.)")


@dataclass(slots=True)
class UiAsset:
    path: Path
    content_type: str
    cache_control: str
    is_index: bool = False


def _parse_version(value: str) -> tuple[int, int, int, str]:
    if not _VERSION_RE.fullmatch(value):
        raise ValueError(f"Version UI/API invalide: {value!r}")
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)(.*)$", value)
    assert match
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4)


def ui_install_root(install_root: Path | None = None) -> Path:
    return (install_root or default_install_root()) / UI_ROOT_DIRNAME


def ui_current_link(install_root: Path | None = None) -> Path:
    return ui_install_root(install_root) / "current"


def current_ui_root(install_root: Path | None = None) -> Path | None:
    current = ui_current_link(install_root)
    if not current.is_symlink():
        return None
    try:
        root = current.resolve(strict=True)
    except (FileNotFoundError, OSError):
        return None
    expected_parent = (ui_install_root(install_root) / "releases").resolve()
    try:
        root.relative_to(expected_parent)
    except ValueError:
        return None
    if not (root / "index.html").is_file() or not (root / "ambient-ui-manifest.json").is_file():
        return None
    return root


def read_ui_manifest(root: Path) -> dict[str, Any]:
    try:
        payload = json.loads((root / "ambient-ui-manifest.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError("ambient-ui-manifest.json absent") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("ambient-ui-manifest.json invalide") from exc
    if not isinstance(payload, dict):
        raise ValueError("Le manifest UI doit être un objet JSON")
    return payload


def validate_ui_manifest(root: Path) -> dict[str, Any]:
    payload = read_ui_manifest(root)
    if payload.get("schema_version") != UI_SCHEMA_VERSION:
        raise ValueError(f"schema_version UI attendu={UI_SCHEMA_VERSION}")
    if payload.get("name") != UI_NAME:
        raise ValueError(f"name attendu={UI_NAME!r}")
    version = str(payload.get("ui_version") or "")
    _parse_version(version)
    entrypoint = str(payload.get("entrypoint") or "index.html")
    if entrypoint != "index.html":
        raise ValueError("entrypoint doit valoir index.html")
    if not (root / entrypoint).is_file():
        raise ValueError("index.html absent du bundle UI")
    api = payload.get("api")
    if not isinstance(api, dict):
        raise ValueError("Le manifest doit contenir api.major et api.minimum")
    try:
        major = int(api.get("major"))
    except (TypeError, ValueError) as exc:
        raise ValueError("api.major invalide") from exc
    minimum = str(api.get("minimum") or "")
    minimum_parsed = _parse_version(minimum)
    current_parsed = _parse_version(API_VERSION)
    if major != current_parsed[0]:
        raise ValueError(f"UI incompatible: API major {major} requise, backend API {API_VERSION}")
    if minimum_parsed > current_parsed:
        raise ValueError(f"UI incompatible: API >= {minimum} requise, backend API {API_VERSION}")
    return payload


def _safe_extract(zip_path: Path, destination: Path) -> None:
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_UI_FILES:
            raise ValueError(f"Archive UI trop volumineuse: {len(infos)} fichiers")
        total = sum(info.file_size for info in infos)
        if total > MAX_UI_UNCOMPRESSED_BYTES:
            raise ValueError(f"Archive UI décompressée trop volumineuse: {total} octets")
        for info in infos:
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Chemin dangereux dans l'archive UI: {info.filename}")
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise ValueError(f"Lien symbolique interdit dans l'archive UI: {info.filename}")
            target = (destination / Path(*path.parts)).resolve()
            base = destination.resolve()
            if target != base and base not in target.parents:
                raise ValueError(f"Extraction UI hors destination: {info.filename}")
        archive.extractall(destination)


def _locate_ui_root(extracted: Path) -> Path:
    candidates: list[Path] = []
    for manifest in extracted.rglob("ambient-ui-manifest.json"):
        root = manifest.parent
        if (root / "index.html").is_file():
            candidates.append(root)
    if len(candidates) != 1:
        raise ValueError(f"Le ZIP UI doit contenir exactement un manifest + index.html; trouvé: {len(candidates)}")
    return candidates[0]


def install_ui_bundle(
    zip_path: Path,
    *,
    install_root: Path | None = None,
    expected_sha256: str | None = None,
    allow_reinstall: bool = False,
) -> dict[str, Any]:
    zip_path = zip_path.expanduser().resolve()
    if not zip_path.is_file():
        raise FileNotFoundError(f"ZIP UI introuvable: {zip_path}")
    actual_hash = sha256_file(zip_path)
    if expected_sha256 and actual_hash.lower() != expected_sha256.lower():
        raise ValueError(f"SHA-256 incorrect. attendu={expected_sha256} obtenu={actual_hash}")

    base = ui_install_root(install_root)
    releases = base / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    current = base / "current"

    with tempfile.TemporaryDirectory(prefix="ambient-ui-install-", dir=base) as temp_dir:
        extracted = Path(temp_dir) / "extracted"
        extracted.mkdir()
        _safe_extract(zip_path, extracted)
        project_root = _locate_ui_root(extracted)
        manifest = validate_ui_manifest(project_root)
        version = str(manifest["ui_version"])
        release_dir = releases / version
        if release_dir.exists() and not allow_reinstall:
            raise ValueError(f"UI {version} déjà installée; utiliser --allow-reinstall pour la remplacer")
        staged = releases / f".{version}.staging-{os.getpid()}"
        if staged.exists():
            shutil.rmtree(staged)
        shutil.copytree(project_root, staged, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        validate_ui_manifest(staged)
        if release_dir.exists():
            shutil.rmtree(release_dir)
        os.replace(staged, release_dir)

    new_link = base / ".current.new"
    if new_link.exists() or new_link.is_symlink():
        new_link.unlink()
    new_link.symlink_to(Path("releases") / version)
    os.replace(new_link, current)

    return {
        "ok": True,
        "ui_version": version,
        "api_version": API_VERSION,
        "path": str(release_dir),
        "current": str(current),
        "sha256": actual_hash,
        "restart_required": False,
    }


def ui_status(install_root: Path | None = None) -> dict[str, Any]:
    root = current_ui_root(install_root)
    if root is None:
        return {"installed": False, "api_version": API_VERSION}
    try:
        manifest = validate_ui_manifest(root)
        error = None
    except ValueError as exc:
        manifest = read_ui_manifest(root)
        error = str(exc)
    return {
        "installed": True,
        "ui_version": manifest.get("ui_version"),
        "api_version": API_VERSION,
        "compatible": error is None,
        "error": error,
        "path": str(root),
        "manifest": manifest,
    }


def _content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".ico": "image/x-icon",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
        ".txt": "text/plain; charset=utf-8",
        ".map": "application/json; charset=utf-8",
    }.get(suffix, "application/octet-stream")


def _cache_control(path: Path, *, is_index: bool) -> str:
    if is_index:
        return "no-cache"
    if "assets" in path.parts and _FINGERPRINT_RE.search(path.name):
        return "public, max-age=31536000, immutable"
    return "public, max-age=3600"


def resolve_ui_asset(target: str, accept: str | None = None, install_root: Path | None = None) -> UiAsset | None:
    root = current_ui_root(install_root)
    if root is None:
        return None

    raw_path = unquote(urlparse(target).path)
    if "\x00" in raw_path:
        return None
    # API/documentation paths are never eligible for SPA fallback or static capture.
    if raw_path == "/docs" or raw_path.startswith("/docs/") or raw_path == "/redoc" or raw_path.startswith("/redoc/"):
        return None
    if raw_path == "/openapi.json" or raw_path.startswith("/api/"):
        return None

    relative = raw_path.lstrip("/")
    candidate = (root / relative).resolve() if relative else root / "index.html"
    try:
        candidate.relative_to(root)
    except ValueError:
        return None

    if candidate.is_file():
        is_index = candidate.name == "index.html" and candidate.parent == root
        return UiAsset(candidate, _content_type(candidate), _cache_control(candidate, is_index=is_index), is_index=is_index)

    # Client-side route: only treat an HTML navigation as SPA. This preserves
    # legacy JSON aliases such as /sessions/{id} for non-browser clients.
    accepts_html = bool(accept and "text/html" in accept.lower())
    if raw_path == "/" or accepts_html:
        index = root / "index.html"
        if index.is_file():
            return UiAsset(index, _content_type(index), "no-cache", is_index=True)
    return None
