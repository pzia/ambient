"""Tests de la fenêtre de journaux récents du support bundle (#135)."""

import json
import subprocess
import zipfile

import pytest

from ambient import diagnostics, metro, store
from ambient.diagnostics import collect_recent_logs, support_bundle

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
    """responses : unit -> (code, stdout, stderr) ou exception à lever."""
    calls = []

    def fake(args):
        calls.append(args)
        unit = args[args.index("-u") + 1]
        response = responses[unit]
        if isinstance(response, Exception):
            raise response
        code, out, err = response
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(diagnostics, "_journalctl", fake)
    return calls


def both(responses_per_unit):
    return {unit: responses_per_unit for unit in diagnostics.LOG_SERVICES}


def test_collect_ok_window_utc_and_correlation(monkeypatch):
    message = json.dumps(
        {
            "event": "JOB.COMPLETED",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "ids": {"job": 7, "asset": "a" * 32, "sid": 3},
        }
    )
    calls = fake_journalctl(
        monkeypatch,
        both((0, entry(NOW - 60, message) + "\n" + entry(NOW - 30, message) + "\n", "")),
    )
    records, manifest = collect_recent_logs(window_minutes=30, now=NOW)
    assert len(records) == 4  # 2 unités × 2 entrées
    assert manifest["window_minutes"] == 30
    assert manifest["requested_since"].endswith("+00:00")
    assert manifest["truncated"] is False
    assert manifest["lines"] == 4
    for unit in diagnostics.LOG_SERVICES:
        assert manifest["services"][unit]["status"] == "ok"
        assert manifest["services"][unit]["lines"] == 2
    for record in records:
        assert record["timestamp"].endswith("+00:00")
        assert record["message"]["ids"]["sid"] == 3
        assert record["message"]["ids"]["asset"] == "a" * 32
    # Fenêtre bornée en durée : --since correspond à la fenêtre demandée.
    for cmd in calls:
        since = int(cmd[cmd.index("--since") + 1].lstrip("@"))
        assert since == int(NOW - 30 * 60)
        assert "-o" in cmd and "json" in cmd


def test_collect_empty_distinct_from_success(monkeypatch, tmp_path):
    fake_journalctl(monkeypatch, both((0, "", "")))
    records, manifest = collect_recent_logs(now=NOW)
    assert records == []
    for unit in diagnostics.LOG_SERVICES:
        assert manifest["services"][unit]["status"] == "empty"
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        # Jamais de fichier de 0 octet présenté comme une collecte réussie.
        assert "logs.jsonl" not in z.namelist()
        assert "logs.json" in z.namelist()
        readme = z.read("README.txt").decode()
    assert "empty" in readme


def test_collect_absent_journal(monkeypatch):
    fake_journalctl(
        monkeypatch, both((1, "", "No journal files were found.\n"))
    )
    records, manifest = collect_recent_logs(now=NOW)
    assert records == []
    for unit in diagnostics.LOG_SERVICES:
        assert manifest["services"][unit]["status"] == "absent"


def test_collect_error_permission_redacted(monkeypatch):
    fake_journalctl(
        monkeypatch,
        both((1, "", "Failed to open journal: Permission denied /home/user/.journal")),
    )
    records, manifest = collect_recent_logs(now=NOW)
    assert records == []
    for unit in diagnostics.LOG_SERVICES:
        info = manifest["services"][unit]
        assert info["status"] == "error"
        assert info["error"]
        assert "/home/user" not in info["error"]


def test_collect_journalctl_missing(monkeypatch):
    fake_journalctl(monkeypatch, both(FileNotFoundError("journalctl")))
    records, manifest = collect_recent_logs(now=NOW)
    assert records == []
    for unit in diagnostics.LOG_SERVICES:
        assert manifest["services"][unit]["status"] == "absent"


def test_collect_truncated_keeps_most_recent(monkeypatch):
    lines = "\n".join(entry(NOW - 10 * (5 - i), f"evt {i}") for i in range(5)) + "\n"
    fake_journalctl(monkeypatch, both((0, lines, "")))
    records, manifest = collect_recent_logs(max_lines=3, now=NOW)
    assert manifest["truncated"] is True
    assert manifest["lines"] == 3
    # Les plus récents sont conservés (2 unités × 5 entrées, borne globale 3).
    assert manifest["coverage"]["newest"] is not None
    assert manifest["coverage"]["oldest"] >= manifest["requested_since"]
    statuses = {i["status"] for i in manifest["services"].values()}
    assert "truncated" in statuses


def test_collect_bounded_in_size(monkeypatch):
    big = json.dumps({"event": "X", "data": "y" * 500})
    lines = "\n".join(entry(NOW - i, big) for i in range(10)) + "\n"
    fake_journalctl(monkeypatch, both((0, lines, "")))
    records, manifest = collect_recent_logs(max_bytes=2000, now=NOW)
    assert manifest["truncated"] is True
    assert manifest["bytes"] <= 2000 + 600  # au plus une entrée force-conservée
    assert 0 < manifest["lines"] < 20


def test_redaction_at_collection(monkeypatch, tmp_path):
    secret_message = json.dumps(
        {
            "event": "TEST",
            "text": "TRANSCRIPT PRIVÉ",
            "token": "abc123",
            "detail": "voir /home/user/.local/share/ambient/hot/db",
            "auth": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig",
            "ids": {"sid": 3, "asset": "a" * 32},
        }
    )
    raw = "traceback /home/user/secret.py Bearer token123 eyJhbGciOiJIUzI1NiJ9.x.y"
    fake_journalctl(
        monkeypatch,
        both((0, entry(NOW - 60, secret_message) + "\n" + entry(NOW - 30, raw) + "\n", "")),
    )
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        content = b"".join(z.read(n) for n in z.namelist()).decode()
        records = [
            json.loads(line)
            for line in z.read("logs.jsonl").decode().splitlines()
            if line.strip()
        ]
    for secret in (
        "TRANSCRIPT PRIVÉ",
        "abc123",
        "/home/user",
        "Bearer",
        "eyJhbGciOiJIUzI1NiJ9",
        "token123",
    ):
        assert secret not in content, secret
    # Les identifiants de corrélation non sensibles sont conservés.
    structured = [r for r in records if isinstance(r["message"], dict)]
    assert structured and structured[0]["message"]["ids"]["sid"] == 3
    assert structured[0]["message"]["text"] == "[redacted]"
    assert structured[0]["message"]["token"] == "[redacted]"


def test_support_bundle_includes_logs_and_readme(monkeypatch, tmp_path):
    message = json.dumps({"event": "JOB.STARTED", "ids": {"job": 1, "sid": 2}})
    fake_journalctl(monkeypatch, both((0, entry(NOW - 60, message) + "\n", "")))
    bundle = tmp_path / "support.zip"
    support_bundle(bundle, logs_window=15)
    with zipfile.ZipFile(bundle) as z:
        assert set(z.namelist()) == {
            "doctor.json",
            "workers.json",
            "logs.json",
            "logs.jsonl",
            "README.txt",
        }
        manifest = json.loads(z.read("logs.json"))
        readme = z.read("README.txt").decode()
        lines = z.read("logs.jsonl").decode().splitlines()
    assert manifest["window_minutes"] == 15
    assert manifest["lines"] == 2
    assert len(lines) == 2
    assert "15 minutes" in readme
    assert "ok" in readme


def test_support_bundle_survives_collection_failure(monkeypatch, tmp_path):
    def boom(args):
        raise RuntimeError("erreur inattendue /home/user/x")

    monkeypatch.setattr(diagnostics, "_journalctl", boom)
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        assert "doctor.json" in z.namelist()
        manifest = json.loads(z.read("logs.json"))
        content = b"".join(z.read(n) for n in z.namelist()).decode()
    assert manifest["status"] == "error"
    assert "/home/user" not in content
