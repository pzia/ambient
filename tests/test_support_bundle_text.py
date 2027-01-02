"""Tests de l'export texte concaténé du support bundle (#136)."""

import json
import subprocess

import pytest

from ambient import diagnostics, metro, store
from ambient.diagnostics import (
    bundle_parts,
    format_text_export,
    support_bundle,
    support_bundle_text,
)

NOW = 1_767_225_600.0  # 2026-01-01T00:00:00Z


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    # #265 : ces tests ciblent le chemin journald (#135) ; le store
    # applicatif, désormais source primaire, est coupé pour l'exercer.
    monkeypatch.setattr(metro, "record_event", lambda *a, **k: None)


def entry(epoch, message):
    return json.dumps(
        {
            "__REALTIME_TIMESTAMP": str(int(epoch * 1_000_000)),
            "MESSAGE": message,
        }
    )


def fake_journalctl(monkeypatch, responses):
    def fake(args):
        unit = args[args.index("-u") + 1]
        response = responses[unit]
        if isinstance(response, Exception):
            raise response
        code, out, err = response
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(diagnostics, "_journalctl", fake)


def both(response):
    return {unit: response for unit in diagnostics.LOG_SERVICES}


def test_text_export_order_markers_and_metadata(monkeypatch, tmp_path):
    message = json.dumps({"event": "JOB.STARTED", "ids": {"job": 1, "sid": 2}})
    fake_journalctl(monkeypatch, both((0, entry(NOW - 60, message) + "\n", "")))
    out = tmp_path / "bundle.txt"
    support_bundle_text(out, logs_window=15)
    text = out.read_text(encoding="utf-8")
    # En-tête : version, date UTC, fenêtre, politique d'expurgation.
    assert "Ambient support bundle" in text
    assert "Date UTC :" in text and "+00:00" in text
    assert "Fenêtre de journaux : 15 minutes" in text
    assert "Expurgation" in text
    # Ordre documenté : README puis doctor, workers, logs.json, logs.jsonl.
    begins = [
        line for line in text.splitlines() if line.startswith("=== BEGIN FILE ")
    ]
    names = [line.split()[3] for line in begins]
    assert names == ["README.txt", "doctor.json", "workers.json", "logs.json", "logs.jsonl"]
    for line in begins:
        assert "type=text" in line and "octets=" in line and "statut=inclus" in line
    assert text.count("=== END FILE ") == 5
    # Chaque fichier texte est présent une seule fois.
    assert text.count('"event": "JOB.STARTED"') == 2  # 2 unités, dans logs.jsonl


def test_text_export_empty_logs_explicit(monkeypatch, tmp_path):
    fake_journalctl(monkeypatch, both((0, "", "")))
    out = tmp_path / "bundle.txt"
    support_bundle_text(out)
    text = out.read_text(encoding="utf-8")
    # Jamais silencieusement omis : statut vide explicite, sans contenu.
    begin = [line for line in text.splitlines() if line.startswith("=== BEGIN FILE logs.jsonl")]
    assert begin and "statut=vide" in begin[0] and "octets=0" in begin[0]


def test_text_export_truncated_logs_explicit(monkeypatch, tmp_path):
    lines = "\n".join(entry(NOW - i, f"evt {i}") for i in range(10)) + "\n"
    fake_journalctl(monkeypatch, both((0, lines, "")))
    monkeypatch.setattr(diagnostics, "MAX_LOGS_LINES", 3)
    out = tmp_path / "bundle.txt"
    support_bundle_text(out)
    text = out.read_text(encoding="utf-8")
    begin = [line for line in text.splitlines() if line.startswith("=== BEGIN FILE logs.jsonl")]
    assert begin and "statut=tronqué" in begin[0]


def test_text_export_collection_error_explicit(monkeypatch, tmp_path):
    def boom(args):
        raise RuntimeError("panne /home/user/x")

    monkeypatch.setattr(diagnostics, "_journalctl", boom)
    out = tmp_path / "bundle.txt"
    support_bundle_text(out)
    text = out.read_text(encoding="utf-8")
    begin = [line for line in text.splitlines() if line.startswith("=== BEGIN FILE logs.jsonl")]
    assert begin and "statut=erreur" in begin[0]
    assert "erreur :" in text
    assert "/home/user" not in text


def test_text_export_marker_inside_content_and_byte_count(monkeypatch):
    parts = [
        {
            "name": "piege.txt",
            "kind": "text",
            "status": "inclus",
            "content": "avant\n=== BEGIN FILE faux | type=text | octets=1 | statut=inclus ===\naprès\n",
        }
    ]
    text = format_text_export(parts, {"window_minutes": 30}, now=NOW)
    # Le contenu piège est conservé tel quel, sans reformatage.
    assert "=== BEGIN FILE faux | type=text | octets=1 | statut=inclus ===" in text
    begin = [line for line in text.splitlines() if line.startswith("=== BEGIN FILE piège") or "BEGIN FILE piege.txt" in line]
    assert begin
    # Le compte d'octets exact lève l'ambiguïté pour un parseur.
    expected = len(parts[0]["content"].encode("utf-8"))
    assert f"octets={expected}" in begin[0]


def test_text_export_utf8_multiline_and_binary_ignored(monkeypatch):
    parts = [
        {
            "name": "unicode.json",
            "kind": "text",
            "status": "inclus",
            "content": '{\n  "clé": "valeur accentuée 🐦",\n  "ligne": 2\n}',
        },
        {
            "name": "audio.wav",
            "kind": "binary",
            "status": "inclus",
            "content": None,
        },
    ]
    text = format_text_export(parts, {"window_minutes": 30}, now=NOW)
    assert "valeur accentuée 🐦" in text
    assert '"ligne": 2' in text
    begin = [line for line in text.splitlines() if "BEGIN FILE audio.wav" in line]
    assert begin and "type=binary" in begin[0] and "statut=ignoré" in begin[0]
    # Aucun contenu binaire n'est inclus.
    end = text.index("=== END FILE audio.wav ===")
    assert text[begin[0] and text.index(begin[0]):end].count("\n") <= 2


def test_text_export_big_file_fully_included(monkeypatch):
    big = "x" * 200_000
    parts = [{"name": "gros.json", "kind": "text", "status": "inclus", "content": big}]
    text = format_text_export(parts, {"window_minutes": 30}, now=NOW)
    assert big in text
    assert f"octets={len(big)}" in text


def test_text_export_no_secrets(monkeypatch, tmp_path):
    secret = json.dumps(
        {
            "event": "TEST",
            "text": "TRANSCRIPT PRIVÉ",
            "token": "abc123",
            "detail": "/home/user/.local/share/ambient/hot/db",
            "ids": {"sid": 3},
        }
    )
    fake_journalctl(monkeypatch, both((0, entry(NOW - 60, secret) + "\n", "")))
    out = tmp_path / "bundle.txt"
    support_bundle_text(out)
    text = out.read_text(encoding="utf-8")
    for value in ("TRANSCRIPT PRIVÉ", "abc123", "/home/user"):
        assert value not in text
    assert '"sid": 3' in text  # corrélation conservée


def test_zip_format_unchanged(monkeypatch, tmp_path):
    message = json.dumps({"event": "JOB.STARTED", "ids": {"job": 1}})
    fake_journalctl(monkeypatch, both((0, entry(NOW - 60, message) + "\n", "")))
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    import zipfile

    with zipfile.ZipFile(bundle) as z:
        assert set(z.namelist()) == {
            "doctor.json",
            "workers.json",
            "logs.json",
            "logs.jsonl",
            "README.txt",
        }


def test_bundle_parts_shared_between_formats(monkeypatch):
    message = json.dumps({"event": "JOB.STARTED", "ids": {"job": 1}})
    fake_journalctl(monkeypatch, both((0, entry(NOW - 60, message) + "\n", "")))
    parts, manifest = bundle_parts(logs_window=15)
    assert [p["name"] for p in parts] == [
        "README.txt",
        "doctor.json",
        "workers.json",
        "logs.json",
        "logs.jsonl",
    ]
    assert manifest["window_minutes"] == 15
    assert all(p["kind"] == "text" for p in parts)
