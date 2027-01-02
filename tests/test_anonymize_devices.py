"""Tests de l'anonymisation des périphériques dans les exports (#157).

Les noms PipeWire peuvent contenir des identifiants matériels (série USB,
adresse Bluetooth) : ils ne doivent apparaître dans aucun fichier exporté,
tout en restant intacts dans le diagnostic local.
"""

import json
import subprocess
import zipfile

import pytest

from ambient import diagnostics, metro, store
from ambient.diagnostics import support_bundle, support_bundle_text

USB = "alsa_input.usb-Fabricant_Micro_USB_1234-00.mono-fallback"
BT = "bluez_input.AA_BB_CC_DD_EE_FF.mono-fallback"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    # #265 : ces tests ciblent le chemin journald (#135) ; le store
    # applicatif, désormais source primaire, est coupé pour l'exercer.
    monkeypatch.setattr(metro, "record_event", lambda *a, **k: None)


def publish_tracks(names):
    tracks = {
        name: {"frames_read": 100 + i, "frames_lost": 0, "write_errors": 0, "restarts": 0}
        for i, name in enumerate(names)
    }
    stats = {
        "state": "ok",
        "cause": None,
        "frames_read": 100,
        "frames_lost": 0,
        "track_restarts": 0,
        "write_errors": 0,
        "tracks": tracks,
        "updated": 0.0,
    }
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('capture:stats',?)",
            (json.dumps(stats),),
        )


def fake_journalctl(monkeypatch, lines):
    def fake(args):
        return subprocess.CompletedProcess(args, 0, lines, "")

    monkeypatch.setattr(diagnostics, "_journalctl", fake)


def track_error_line(name):
    record = {
        "event": "CAPTURE.TRACK_ERROR",
        "level": "error",
        "component": "audio",
        "ids": {"track": name},
        "kind": "OSError",
    }
    entry = {
        "__REALTIME_TIMESTAMP": "1767225600000000",
        "MESSAGE": json.dumps(record),
    }
    return json.dumps(entry) + "\n"


def test_zip_export_anonymizes_usb_and_bluetooth_names(tmp_path):
    publish_tracks([USB, BT])
    fake_journalctl(pytest.MonkeyPatch(), "")
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        content = b"".join(z.read(n) for n in z.namelist()).decode()
        doctor = json.loads(z.read("doctor.json"))
    assert USB not in content
    assert BT not in content
    assert "AA_BB_CC_DD_EE_FF" not in content
    assert "1234" not in content
    # Compteurs par piste conservés sous les alias, clés imbriquées comprises.
    tracks = doctor["capture"]["tracks"]
    assert sorted(tracks) == ["piste-1", "piste-2"]
    assert sorted(t["frames_read"] for t in tracks.values()) == [100, 101]


def test_logs_export_anonymizes_track_ids(tmp_path, monkeypatch):
    publish_tracks([USB])

    def fake(args):
        unit = args[args.index("-u") + 1]
        lines = track_error_line(USB) + track_error_line(BT) if unit.endswith("api.service") else ""
        return subprocess.CompletedProcess(args, 0, lines, "")

    monkeypatch.setattr(diagnostics, "_journalctl", fake)
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        content = b"".join(z.read(n) for n in z.namelist()).decode()
        lines = z.read("logs.jsonl").decode().splitlines()
        doctor = json.loads(z.read("doctor.json"))
    assert USB not in content
    assert BT not in content
    records = [json.loads(line) for line in lines if line.strip()]
    tracks = [r["message"]["ids"]["track"] for r in records]
    assert sorted(tracks) == ["piste-1", "piste-2"]
    # Cohérence dans le rapport : le même nom porte le même alias partout.
    alias_usb = next(k for k, v in doctor["capture"]["tracks"].items() if v["frames_read"] == 100)
    assert alias_usb in tracks


def test_text_export_anonymized(tmp_path, monkeypatch):
    publish_tracks([USB, BT])
    fake_journalctl(monkeypatch, track_error_line(USB))
    out = tmp_path / "bundle.txt"
    support_bundle_text(out)
    text = out.read_text(encoding="utf-8")
    assert USB not in text
    assert BT not in text
    assert "piste-1" in text and "piste-2" in text


def test_aliases_deterministic_across_exports(tmp_path, monkeypatch):
    publish_tracks([USB, BT])
    fake_journalctl(monkeypatch, "")
    first = tmp_path / "a.zip"
    second = tmp_path / "b.zip"
    support_bundle(first)
    support_bundle(second)
    with zipfile.ZipFile(first) as z:
        doctor_a = json.loads(z.read("doctor.json"))
    with zipfile.ZipFile(second) as z:
        doctor_b = json.loads(z.read("doctor.json"))
    assert doctor_a["capture"]["tracks"] == doctor_b["capture"]["tracks"]


def test_prefix_names_do_not_corrupt(tmp_path, monkeypatch):
    """Un nom préfixe d'un autre ne doit pas corrompre son alias."""
    publish_tracks(["mic", "mic2"])
    fake_journalctl(monkeypatch, "")
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        doctor = json.loads(z.read("doctor.json"))
        content = b"".join(z.read(n) for n in z.namelist()).decode()
    tracks = doctor["capture"]["tracks"]
    assert sorted(tracks) == ["piste-1", "piste-2"]
    assert '"mic"' not in content
    assert '"mic2"' not in content


def test_local_diagnostic_keeps_real_names(tmp_path, monkeypatch):
    """Seule la frontière d'export est anonymisée : le local reste intact."""
    publish_tracks([USB])
    fake_journalctl(monkeypatch, "")
    with store.db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.sources',json('[]')) where id=1"
        )
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    # La base locale conserve les vrais noms et les réglages sont inchangés.
    with store.db() as d:
        row = d.execute(
            "select value from runtime where key='capture:stats'"
        ).fetchone()
        config = d.execute("select value from config where id=1").fetchone()
    assert USB in row[0]
    assert json.loads(config[0])["sources"] == []
    # Le doctor local (API/CLI) affiche toujours les vrais noms.
    report = diagnostics.doctor()
    assert USB in report["capture"]["tracks"]


def test_configured_sources_are_aliases_too(tmp_path, monkeypatch):
    """Une source configurée absente des pistes est tout de même anonymisée."""
    publish_tracks([])
    with store.db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.sources',json(?)) where id=1",
            (json.dumps([USB]),),
        )
    fake_journalctl(monkeypatch, track_error_line(USB))
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        content = b"".join(z.read(n) for n in z.namelist()).decode()
    assert USB not in content
    assert "piste-1" in content


def test_wanted_and_per_source_status_are_anonymized(tmp_path, monkeypatch):
    """#175 : les noms dans ``capture.wanted`` et ``capture_sources`` (statut
    par source) sont aliasés dans l'export, comme les pistes."""
    import time

    from ambient import audio, update

    update.set_record(True)
    with store.db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.sources',json(?)) where id=1",
            (json.dumps([USB, BT]),),
        )
    now = audio.elapsed()
    tracks = {
        name: {
            "frames_read": 100,
            "frames_lost": 0,
            "write_errors": 0,
            "restarts": 0,
            "last": now - 1,
        }
        for name in (USB, BT)
    }
    stats = {
        "state": "ok",
        "cause": None,
        "frames_read": 200,
        "frames_lost": 0,
        "track_restarts": 0,
        "write_errors": 0,
        "wanted": [USB, BT],
        "tracks": tracks,
        "updated": time.time(),
    }
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('capture:stats',?)",
            (json.dumps(stats),),
        )
        d.execute(
            "insert or replace into runtime values('pcm',?)",
            (json.dumps([now - 1, now - 1]),),
        )
    fake_journalctl(monkeypatch, "")
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        content = b"".join(z.read(n) for n in z.namelist()).decode()
        report = json.loads(z.read("doctor.json"))
    assert USB not in content
    assert BT not in content
    assert "AA_BB_CC_DD_EE_FF" not in content
    assert sorted(report["capture"]["wanted"]) == ["piste-1", "piste-2"]
    assert sorted(report["capture_sources"]) == ["piste-1", "piste-2"]
    assert sorted(report["capture"]["tracks"]) == ["piste-1", "piste-2"]
    # Le diagnostic local conserve les vrais noms.
    local = diagnostics.doctor()
    assert USB in local["capture"]["wanted"]
    assert USB in local["capture_sources"]
