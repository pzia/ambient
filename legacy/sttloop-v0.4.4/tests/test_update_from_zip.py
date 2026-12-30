from __future__ import annotations

import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "update-from-zip.py"


def _project(root: Path, version: str = "0.2.2") -> None:
    root.mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        f'''[project]\nname = "albert-vosk-loop"\nversion = "{version}"\n''',
        encoding="utf-8",
    )
    (root / "sttloop").mkdir()
    (root / "sttloop" / "old.py").write_text("old\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=keep-me\n", encoding="utf-8")
    (root / "custom.txt").write_text("keep custom\n", encoding="utf-8")


def _release(zip_path: Path, version: str = "0.2.3") -> None:
    name = f"albert-vosk-loop-{version}"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{name}/pyproject.toml", f'''[project]\nname = "albert-vosk-loop"\nversion = "{version}"\n''')
        z.writestr(f"{name}/sttloop/new.py", "new\n")
        z.writestr(f"{name}/README.md", "new readme\n")
        z.writestr(f"{name}/.env.example", "EXAMPLE=yes\n")


def test_update_preserves_env_and_custom_files(tmp_path: Path):
    project = tmp_path / "project"
    _project(project)
    archive = tmp_path / "release.zip"
    _release(archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    Path(str(archive) + ".sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")

    r = subprocess.run(
        [sys.executable, str(SCRIPT), str(archive), "--project-dir", str(project), "--no-reinstall"],
        text=True,
        capture_output=True,
    )
    assert r.returncode == 0, r.stderr
    assert (project / ".env").read_text() == "SECRET=keep-me\n"
    assert (project / "custom.txt").read_text() == "keep custom\n"
    assert not (project / "sttloop" / "old.py").exists()
    assert (project / "sttloop" / "new.py").exists()
    assert 'version = "0.2.3"' in (project / "pyproject.toml").read_text()


def test_update_rejects_bad_sha256(tmp_path: Path):
    project = tmp_path / "project"
    _project(project)
    archive = tmp_path / "release.zip"
    _release(archive)
    Path(str(archive) + ".sha256").write_text("0" * 64 + "  release.zip\n", encoding="utf-8")

    r = subprocess.run(
        [sys.executable, str(SCRIPT), str(archive), "--project-dir", str(project), "--no-reinstall"],
        text=True,
        capture_output=True,
    )
    assert r.returncode == 2
    assert "SHA256 invalide" in r.stderr
    assert (project / "sttloop" / "old.py").exists()


def test_update_rejects_path_traversal(tmp_path: Path):
    project = tmp_path / "project"
    _project(project)
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("../evil.txt", "nope")
        z.writestr("albert-vosk-loop-0.2.3/pyproject.toml", '[project]\nname="albert-vosk-loop"\nversion="0.2.3"\n')

    r = subprocess.run(
        [sys.executable, str(SCRIPT), str(archive), "--project-dir", str(project), "--no-reinstall"],
        text=True,
        capture_output=True,
    )
    assert r.returncode == 2
    assert "path traversal" in r.stderr
    assert not (tmp_path / "evil.txt").exists()
