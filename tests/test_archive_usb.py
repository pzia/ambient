"""Tests pour la sécurité du stockage USB (ticket #37).

Utilise uniquement des volumes simulés et de l'injection de fautes.
Aucune validation matérielle réelle n'est affirmée.
"""

import hashlib
import json
import time

import pytest

from ambient import archive, audio, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()


@pytest.fixture
def usb_volume(tmp_path, monkeypatch):
    """Crée un volume USB simulé."""
    usb = tmp_path / "usb"
    usb.mkdir()
    uuid = "TEST-UUID-1234"
    monkeypatch.setattr(archive, "volumes", lambda: {uuid: usb})
    return usb, uuid


def test_verify_mount_detects_unmounted(tmp_path, monkeypatch):
    """Vérifie qu'un volume démonté est détecté."""
    monkeypatch.setattr(archive, "volumes", lambda: {})
    assert not archive.verify_mount("SOME-UUID")
    assert archive.verify_mount("")  # Volume local toujours valide


def test_folder_raises_when_volume_unmounted(tmp_path, monkeypatch):
    """folder() lève une erreur si le volume n'est pas monté."""
    monkeypatch.setattr(archive, "volumes", lambda: {})
    with pytest.raises(KeyError):
        archive.folder("UNMOUNTED-UUID")


def test_folder_no_create_when_unmounted(tmp_path, monkeypatch):
    """folder(create=False) lève FileNotFoundError si le dossier n'existe pas."""
    usb = tmp_path / "usb"
    usb.mkdir()
    uuid = "TEST-UUID"
    monkeypatch.setattr(archive, "volumes", lambda: {uuid: usb})
    with pytest.raises(FileNotFoundError):
        archive.folder(uuid, create=False)


def test_publish_detects_unmount_during_write(tmp_path, monkeypatch, usb_volume):
    """publish() détecte un démontage pendant l'écriture."""
    usb, uuid = usb_volume
    target = usb / "Ambient-2" / "test.wav"
    target.parent.mkdir(parents=True)

    call_count = [0]

    def mock_volumes():
        call_count[0] += 1
        if call_count[0] > 2:  # Simule un démontage après 2 appels
            return {}
        return {uuid: usb}

    monkeypatch.setattr(archive, "volumes", mock_volumes)
    with pytest.raises(OSError):
        archive.publish(target, b"test data", uuid=uuid)


def test_publish_rejects_wrong_path(tmp_path, monkeypatch, usb_volume):
    """publish() rejette un chemin qui n'est pas sur le volume attendu."""
    usb, uuid = usb_volume
    wrong_path = tmp_path / "wrong" / "test.wav"
    wrong_path.parent.mkdir(parents=True)
    with pytest.raises(OSError):
        archive.publish(wrong_path, b"test", uuid=uuid)


def test_transfer_state_persistence(tmp_path):
    """Vérifie la persistance de l'état des transferts."""
    archive.set_transfer_state("asset-1", "copying")
    assert archive.transfer_state("asset-1") == "copying"
    archive.set_transfer_state("asset-1", "copied")
    assert archive.transfer_state("asset-1") == "copied"
    archive.clear_transfer_state("asset-1")
    assert archive.transfer_state("asset-1") is None


def test_reconcile_clears_orphaned_transfer(tmp_path):
    """La réconciliation nettoie les transferts orphelins."""
    archive.set_transfer_state("nonexistent-asset", "copying")
    archive.reconcile_transfers()
    assert archive.transfer_state("nonexistent-asset") is None


def test_reconcile_resumes_copying_transfer(tmp_path, usb_volume, monkeypatch):
    """La réconciliation reprend un transfert interrompu pendant la copie."""
    usb, uuid = usb_volume
    # Crée un asset (audio.save gère sa propre connexion DB)
    audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db() as d:
        asset = d.execute("select * from assets limit 1").fetchone()
        asset_id = asset["id"]

    # Simule un transfert interrompu
    archive.set_transfer_state(asset_id, "copying")

    # La réconciliation devrait détecter que le fichier source est valide
    # et passer l'état à "copied"
    archive.reconcile_transfers()
    assert archive.transfer_state(asset_id) == "copied"


def test_maintain_no_write_when_usb_unmounted(tmp_path, monkeypatch):
    """maintain() n'écrit rien si le volume USB configuré est démonté."""
    # Crée d'abord l'asset
    audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        d.execute("update config set value=?", (json.dumps({"volume": "UNMOUNTED"}),))
        d.execute("update assets set done=1")
        d.execute("update jobs set state='completed'")

    # Simule un volume démonté
    monkeypatch.setattr(archive, "volumes", lambda: {})

    # Exécute maintain()
    archive.maintain()

    # Vérifie qu'aucun fichier session n'a été créé dans le dossier local archive
    local_archive = store.root() / "archive"
    if local_archive.exists():
        assert not any(local_archive.glob("session-*.md"))


def test_maintain_migrates_when_usb_mounted(tmp_path, monkeypatch, usb_volume):
    """maintain() migre correctement quand le volume USB est monté."""
    usb, uuid = usb_volume
    # Crée d'abord l'asset
    audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        d.execute("update config set value=?", (json.dumps({"volume": uuid}),))
        d.execute("update assets set done=1")
        d.execute("update jobs set state='completed'")
        asset = d.execute("select * from assets limit 1").fetchone()
        asset_id = asset["id"]
        sha = asset["sha"]

    archive.maintain()

    # Vérifie que le fichier a été migré vers USB
    usb_files = list(usb.rglob("*.wav"))
    assert len(usb_files) == 1
    assert hashlib.sha256(usb_files[0].read_bytes()).hexdigest() == sha

    # Vérifie que le fichier local a été supprimé
    local_file = store.root() / "hot" / asset_id
    assert not local_file.exists()

    # Vérifie que l'état de transfert a été nettoyé
    assert archive.transfer_state(asset_id) is None


def test_finish_purge_detects_unmount(tmp_path, monkeypatch, usb_volume):
    """finish_purge() refuse de purger si le volume est démonté."""
    usb, uuid = usb_volume
    # Crée l'asset
    audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        d.execute("update config set value=?", (json.dumps({"volume": uuid}),))
        d.execute("update assets set done=1, volume=?", (uuid,))
        asset = d.execute("select * from assets limit 1").fetchone()
        asset_id = asset["id"]

    # Crée le fichier sur USB
    usb_folder = usb / "Ambient-2"
    usb_folder.mkdir(parents=True)
    usb_file = usb_folder / (asset_id + ".wav")
    usb_file.write_bytes(b"\x00\x01" * 16000)

    # Simule un démontage
    monkeypatch.setattr(archive, "volumes", lambda: {})

    with pytest.raises(OSError):
        archive.finish_purge(asset)

    # Vérifie que le fichier n'a pas été supprimé
    assert usb_file.exists()


def test_pinned_session_protected_from_purge(tmp_path, monkeypatch):
    """Les sessions épinglées ne sont pas purgées."""
    sid = audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        d.execute("update sessions set pin=1 where id=?", (sid,))
        d.execute("update assets set done=0")  # Très ancien
        d.execute("update jobs set state='completed'")
        asset = d.execute("select * from assets limit 1").fetchone()
        asset_id = asset["id"]

    archive.maintain()

    # Vérifie que l'asset n'a pas été purgé
    with store.db() as d:
        volume = d.execute(
            "select volume from assets where id=?", (asset_id,)
        ).fetchone()[0]
        assert volume != "purged"


def test_disk_full_simulation(tmp_path, monkeypatch, usb_volume):
    """Simule une erreur de disque plein pendant publish()."""
    usb, uuid = usb_volume
    target = usb / "Ambient-2" / "test.wav"
    target.parent.mkdir(parents=True)

    # Crée d'abord l'asset avec une date récente pour éviter la purge
    audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        config = {"volume": uuid, "days": 365}
        d.execute("update config set value=?", (json.dumps(config),))
        # Met done à maintenant pour éviter la purge par ancienneté
        d.execute("update assets set done=?", (time.time(),))
        d.execute("update jobs set state='completed'")
        asset = d.execute("select * from assets limit 1").fetchone()
        asset_id = asset["id"]

    def mock_publish_raise(*args, **kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(archive, "publish", mock_publish_raise)

    # maintain() ne devrait pas planter
    archive.maintain()

    # Vérifie que l'asset reste en volume local car le transfert a échoué
    with store.db() as d:
        asset = d.execute("select * from assets where id=?", (asset_id,)).fetchone()
        assert asset["volume"] == ""


def test_archive_visibility_absent_write_error_and_remount(tmp_path, monkeypatch):
    """#158 : visibilité des retards, volume absent, erreur d'écriture et remontage."""
    from ambient import diagnostics

    uuid = "USB-VIS-158"
    usb = tmp_path / "usb_vis"
    usb.mkdir()
    with store.db(True) as d:
        d.execute("update config set value=?", (json.dumps({"volume": uuid}),))

    audio.save(b"f" * 32000, "mic", 100.0, aid="f" * 32)
    with store.db(True) as d:
        d.execute("update jobs set state='completed'")
        d.execute("update assets set done=?", (time.time() - 30.0,))

    # 1. Volume absent
    monkeypatch.setattr(archive, "volumes", lambda: {})
    archive.maintain()
    st = diagnostics.doctor()["archive"]
    assert st["pending_transfers"] == 1
    assert st["pending_oldest_age_s"] >= 29.0
    assert st["pending_volume"] == uuid
    assert st["last_error_code"] == "ARCHIVE.VOLUME_UNAVAILABLE"
    assert st["retries"] == 1
    assert st["last_success_at"] is None
    assert (store.root() / "hot" / ("f" * 32)).exists()

    # 2. Volume remonté mais erreur d'écriture
    monkeypatch.setattr(archive, "volumes", lambda: {uuid: usb})
    orig_publish = archive.publish

    def fail_publish(*args, **kwargs):
        raise OSError("I/O error")

    monkeypatch.setattr(archive, "publish", fail_publish)
    archive.maintain()
    st = diagnostics.doctor()["archive"]
    assert st["pending_transfers"] == 1
    assert st["last_error_code"] == "ARCHIVE.WRITE_FAILED"
    assert st["retries"] == 2
    assert (store.root() / "hot" / ("f" * 32)).exists()

    # 3. Remontage sain : résorption de la file et mise à jour du diagnostic
    monkeypatch.setattr(archive, "publish", orig_publish)
    archive.maintain()
    st = diagnostics.doctor()["archive"]
    assert st["pending_transfers"] == 0
    assert st["pending_oldest_age_s"] is None
    assert st["last_success_at"] is not None
    assert not (store.root() / "hot" / ("f" * 32)).exists()


@pytest.mark.parametrize("state", ["pending", "running", "failed"])
def test_asset_with_unfinished_job_protected_from_purge(tmp_path, monkeypatch, state):
    """#181 : un audio nécessaire à un job pending/running/failed (récupérable)
    n'est jamais purgé silencieusement, même ancient et sans pin."""
    audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        # Asset très ancien, job non terminé : doit être protégé
        d.execute("update assets set done=0")
        d.execute("update jobs set state=?", (state,))
        asset_id = d.execute("select id from assets limit 1").fetchone()[0]

    archive.maintain()

    with store.db() as d:
        volume = d.execute(
            "select volume from assets where id=?", (asset_id,)
        ).fetchone()[0]
        assert volume != "purged", f"asset purgé malgré job {state}"
        # Le fichier WAV local est toujours présent
        from ambient import archive as arch

        row = d.execute("select * from assets where id=?", (asset_id,)).fetchone()
        path = arch.location(row)
        assert path.is_file()
