"""#192 : sauvegarde et restauration manuelles sur racines XDG isolées.

Couvre : backup/restore sur racine vierge avec manifeste et empreintes,
exclusion des secrets, désactivation des consentements distants, refus de
destination non vide, intégrité SQLite et interruption.
"""

import json
import sqlite3
import zipfile

import pytest

from ambient import audio, backup, core, store


@pytest.fixture
def source_root(tmp_path, monkeypatch):
    """Racine source peuplée avec une session, un asset audio et des
    consentements distants activés."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "source"))
    store.init()
    with store.db(True) as d:
        sid = core.create(d, "Session backup")
        core.change(
            d,
            sid,
            core.Edit(oid="init-1", base=0, pos=0, before="", insert="Bonjour"),
        )
    audio.save(b"RIFF" + b"\x00" * 100, "mic", 0.0, sid=sid, aid="a" * 32)
    # Active des consentements distants + registre pour vérifier la désactivation
    from ambient import api
    from ambient.config import Settings

    api.configure(
        Settings(
            allow_summary=True,
            allow_stt=True,
            allow_documents=True,
            allow_diagnostic=True,
            provider="https://example.org/v1",
            summary_model="m",
            stt_model="m",
            providers=[
                {"name": "alpha", "url": "https://a.example.org/v1", "summary_model": "m"}
            ],
            usage_provider={"summary": "alpha"},
        )
    )
    # Simule une clé API stockée à part (ne doit JAMAIS être dans le backup)
    key_dir = store.root() / "hot"
    (key_dir / "key-secret").write_text("SECRET_API_KEY")
    return tmp_path / "source"


def test_backup_restore_virgin_root(source_root, tmp_path, monkeypatch):
    """Backup puis restore sur racine vierge : manifeste, empreintes et
données restaurées sont conformes."""
    zip_path = tmp_path / "backup.zip"
    manifest = backup.create_backup(zip_path)
    assert manifest["version"] == backup.BACKUP_VERSION
    assert "database" in manifest["categories"]
    assert "audio" in manifest["categories"]
    assert len(manifest["audio"]) == 1
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        assert "database" in names
        assert "manifest.json" in names
        # La clé API ne doit JAMAIS apparaître dans le backup
        for name in names:
            assert b"SECRET_API_KEY" not in z.read(name)

    # Restore sur une racine VIERGE
    dest = tmp_path / "dest"
    monkeypatch.setenv("XDG_DATA_HOME", str(dest))
    manifest = backup.restore_backup(zip_path)
    with store.db() as d:
        s = core.session(d, 1)
        assert s["body"] == "Bonjour"
        # Consentements distants DÉSACTIVÉS après restauration (#192)
        from ambient.store import settings

        c = settings(d)
        assert not c.record
        assert not c.allow_summary
        assert not c.allow_stt
        assert not c.allow_documents
        assert not c.allow_diagnostic
        assert c.providers == []
        assert c.usage_provider == {}
    # Audio restauré avec la bonne empreinte
    audio_path = dest / "ambient" / "hot" / ("a" * 32)
    assert audio_path.is_file()
    assert audio_path.read_bytes().startswith(b"RIFF")
    # Intégrité SQLite
    with sqlite3.connect(audio_path.parent / "db") as d:
        assert d.execute("pragma quick_check").fetchone()[0] == "ok"


def test_restore_refuses_non_empty_destination(source_root, tmp_path, monkeypatch):
    """La restauration refuse d'écraser une installation existante."""
    zip_path = tmp_path / "backup.zip"
    backup.create_backup(zip_path)
    # La destination EST la racine source (non vide)
    with pytest.raises(FileExistsError):
        backup.restore_backup(zip_path)


def test_restore_rejects_tampered_archive(source_root, tmp_path, monkeypatch):
    """Une archive altérée (empreinte non conforme) est refusée."""
    zip_path = tmp_path / "backup.zip"
    backup.create_backup(zip_path)
    # Altère le zip : réécrit le manifest avec une mauvaise empreinte
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(zip_path) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name == "manifest.json":
                manifest = json.loads(data)
                manifest["database_sha256"] = "0" * 64
                data = json.dumps(manifest).encode()
            zout.writestr(name, data)
    dest = tmp_path / "dest2"
    monkeypatch.setenv("XDG_DATA_HOME", str(dest))
    with pytest.raises(ValueError, match="Empreinte"):
        backup.restore_backup(tampered)
    # Rien n'a été écrit (état récupérable après interruption)
    assert not (dest / "ambient" / "hot" / "db").exists()


def test_backup_excludes_mounted_volumes(source_root, tmp_path, monkeypatch):
    """Les assets sur volumes montés sont documentés comme exclus."""
    with store.db(True) as d:
        d.execute(
            "update assets set volume='usb-1' where id=?", ("a" * 32,)
        )
    zip_path = tmp_path / "backup.zip"
    manifest = backup.create_backup(zip_path)
    assert manifest["audio"] == []
    assert manifest["excluded"]["mounted_volumes"] == ["usb-1"]
