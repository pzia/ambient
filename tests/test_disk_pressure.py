"""Tests de la politique de pression disque et de rétention (#103).

Vérifie qu'aucune purge ne supprime silencieusement le seul exemplaire local :
USB configuré débranché, pression disque sans copie redondante, et que le
compteur de purges bloquées est exposé dans doctor.
"""

import time

import pytest

from ambient import api, archive, audio, core, diagnostics, store
from ambient.config import Settings


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def make_local_asset(d, sid, aid, done_ago=0):
    """Crée un asset local uniquement (volume vide) avec un WAV en hot/."""
    d.execute(
        "insert into assets(id,sid,source,start,ms,sha,done) values(?,?,?,?,?,?,?)",
        (aid, sid, "mic", 0, 1000, "x" * 64, time.time() - done_ago),
    )
    (store.root() / "hot" / aid).write_bytes(b"RIFF" + b"0" * 100)


def configure(monkeypatch, volume="", days=7):
    api.configure(Settings(volume=volume, days=days))


def test_no_purge_when_usb_configured_but_unmounted(monkeypatch):
    """#103 : USB configuré débranché + asset local uniquement → on conserve
    le seul exemplaire, même en pression disque."""
    monkeypatch.setattr(archive, "verify_mount", lambda v: False)
    monkeypatch.setattr(archive, "room", lambda: False)  # pression disque
    configure(monkeypatch, volume="usb-test")
    with store.db(True) as d:
        sid = core.create(d)
        make_local_asset(d, sid, "a1")
    archive.maintain()
    with store.db() as d:
        row = d.execute("select volume from assets where id='a1'").fetchone()
        assert row["volume"] == ""  # pas purgé
    assert (store.root() / "hot" / "a1").exists()
    with store.db() as d:
        blocked = d.execute(
            "select value from runtime where key='purge:blocked'"
        ).fetchone()
        assert blocked and int(blocked["value"]) >= 1


def test_no_purge_under_disk_pressure_without_redundant_copy(monkeypatch):
    """#103 : pression disque sans ancienneté et sans copie redondante →
    contre-pression, pas de purge du seul exemplaire (même sans USB)."""
    monkeypatch.setattr(archive, "room", lambda: False)
    configure(monkeypatch, volume="")  # aucun volume configuré
    with store.db(True) as d:
        sid = core.create(d)
        make_local_asset(d, sid, "a1", done_ago=10)  # récent
    archive.maintain()
    with store.db() as d:
        row = d.execute("select volume from assets where id='a1'").fetchone()
        assert row["volume"] == ""
    assert (store.root() / "hot" / "a1").exists()


def test_retention_purge_still_works_without_usb(monkeypatch):
    """#103 : la politique de rétention locale reste effective pour un asset
    assez ancien, sans volume configuré et sans pression disque."""
    monkeypatch.setattr(archive, "room", lambda: True)
    monkeypatch.setattr(archive, "verify_mount", lambda v: True)
    configure(monkeypatch, volume="", days=7)
    with store.db(True) as d:
        sid = core.create(d)
        make_local_asset(d, sid, "a1", done_ago=8 * 86400)  # > 7 jours
    archive.maintain()
    with store.db() as d:
        row = d.execute("select volume from assets where id='a1'").fetchone()
        assert row["volume"] == "purged"
    assert not (store.root() / "hot" / "a1").exists()


def test_doctor_exposes_purge_blocked_and_disk_free(monkeypatch):
    """#103 : doctor expose les purges bloquées et l'espace disque libre."""
    monkeypatch.setattr(archive, "verify_mount", lambda v: False)
    monkeypatch.setattr(archive, "room", lambda: False)
    monkeypatch.setattr(audio, "room", lambda: False)  # doctor utilise audio.room
    configure(monkeypatch, volume="usb-test")
    with store.db(True) as d:
        sid = core.create(d)
        make_local_asset(d, sid, "a1")
    archive.maintain()
    report = diagnostics.doctor()
    assert report["purge_blocked"] >= 1
    assert report["disk_free"] > 0
    assert report["space"] is False  # room() mocké à False
