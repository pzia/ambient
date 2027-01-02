"""Tests de la métrologie centralisée (#265, prérequis P-1 beta).

Store applicatif `logs/metro.db`, rétention < 12 h ET < 1 M entrées, purge à
horloge injectée, collecte store-first avec repli journald, export bundle,
préanalyse LLM agrégée derrière consentement, journal API, métriques
continues et métadonnées de stderr natif (compteurs seuls, jamais de texte).
"""

import json
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, diagnostics, metro, observability, store
from ambient.config import Settings

NOW = 1_767_225_600.0  # 2026-01-01T00:00:00Z


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()
    monkeypatch.setattr(metro, "_last_purge", 0.0)


def record(event="JOB.COMPLETED", ts=NOW, **extra):
    metro.record_event(
        {
            "event": event,
            "level": "info",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "component": "jobs",
            "version": "test",
            **extra,
        },
        now=ts,
    )


def test_store_roundtrip():
    record(ids={"job": 7}, duration_ms=12.5, error_code="X")
    records, manifest = metro.collect(now=NOW + 60)
    assert manifest["source"] == "store"
    assert manifest["status"] == "ok"
    assert len(records) == 1
    r = records[0]
    assert r["event"] == "JOB.COMPLETED"
    assert r["ids"] == {"job": 7}
    assert r["duration_ms"] == 12.5
    assert r["error_code"] == "X"
    assert r["timestamp"].endswith("+00:00")
    assert metro.count(now=NOW + 60) == 1


def test_log_event_dual_writes_to_store():
    observability.log_event("TEST.EVENT", component="test", detail="ok")
    records, _ = metro.collect(now=time.time() + 60)
    assert [r["event"] for r in records] == ["TEST.EVENT"]
    assert records[0]["detail"] == "ok"


def test_redaction_reaches_store():
    observability.log_event(
        "TEST.SECRET",
        component="test",
        text="TRANSCRIPT PRIVÉ",
        token="abc123",
        detail="voir /home/user/.local/share/ambient/hot/db",
        auth="Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig",
    )
    records, _ = metro.collect(now=time.time() + 60)
    blob = json.dumps(records, ensure_ascii=False)
    for secret in ("TRANSCRIPT PRIVÉ", "abc123", "/home/user", "Bearer", "eyJhbGci"):
        assert secret not in blob, secret
    assert records[0]["text"] == "[redacted]"
    assert records[0]["token"] == "[redacted]"


def test_purge_older_than_12h_with_injected_clock():
    record("OLD", ts=NOW - metro.LOG_RETENTION_S - 1)
    record("EDGE", ts=NOW - metro.LOG_RETENTION_S)  # âge exact : purgé (borne stricte)
    record("RECENT", ts=NOW - 60)
    metro.purge(now=NOW)
    records, _ = metro.collect(now=NOW)
    assert [r["event"] for r in records] == ["RECENT"]


def test_purge_beyond_1m_entries_keeps_newest(monkeypatch):
    monkeypatch.setattr(metro, "LOG_MAX_ENTRIES", 5)
    for i in range(12):
        record(f"E{i}", ts=NOW + i)
    metro.purge(now=NOW + 100)
    records, _ = metro.collect(now=NOW + 100)
    assert [r["event"] for r in records] == [f"E{i}" for i in range(7, 12)]


def test_maybe_purge_throttled(monkeypatch):
    monkeypatch.setattr(metro, "PURGE_INTERVAL_S", 60.0)

    def raw_count():
        import sqlite3

        conn = sqlite3.connect(metro._path())
        try:
            return conn.execute("select count(*) from logs").fetchone()[0]
        finally:
            conn.close()

    record("OLD", ts=NOW - metro.LOG_RETENTION_S - 1)
    metro.maybe_purge(now=NOW)  # première purge : autorisée
    assert raw_count() == 0
    record("OLD2", ts=NOW - metro.LOG_RETENTION_S - 1)
    metro.maybe_purge(now=NOW + 1)  # throttlée : ignorée
    assert raw_count() == 1  # OLD2 encore présente
    metro.maybe_purge(now=NOW + 61)  # après l'intervalle : purgée
    assert raw_count() == 0


def test_collect_truncation_keeps_newest_and_flags():
    for i in range(10):
        record(f"E{i}", ts=NOW + i)
    records, manifest = metro.collect(now=NOW + 100, max_entries=3)
    assert manifest["truncated"] is True
    assert [r["event"] for r in records] == ["E7", "E8", "E9"]
    assert manifest["coverage"]["newest"] is not None


def test_collect_bounded_in_bytes():
    for i in range(10):
        record(f"E{i}", ts=NOW + i, blob="y" * 500)
    records, manifest = metro.collect(now=NOW + 100, max_bytes=2000)
    assert manifest["truncated"] is True
    assert 0 < len(records) < 10
    assert manifest["bytes"] <= 2000 + 600


def test_collect_window_excludes_future_and_old():
    record("OLD", ts=NOW - 3600)
    record("IN", ts=NOW - 60)
    record("FUTURE", ts=NOW + 3600)
    records, _ = metro.collect(window_s=600, now=NOW)
    assert [r["event"] for r in records] == ["IN"]


def test_collect_recent_logs_prefers_store():
    record("STORE.EVENT", ts=NOW - 30)
    records, manifest = diagnostics.collect_recent_logs(window_minutes=30, now=NOW)
    assert manifest["source"] == "store"
    assert [r["event"] for r in records] == ["STORE.EVENT"]


def test_collect_recent_logs_falls_back_to_journald(monkeypatch):
    def fake(args):
        message = json.dumps({"event": "JOURNALD.EVENT"})
        line = json.dumps(
            {"__REALTIME_TIMESTAMP": str(int((NOW - 60) * 1_000_000)), "MESSAGE": message}
        )
        return subprocess.CompletedProcess(args, 0, line + "\n", "")

    monkeypatch.setattr(diagnostics, "_journalctl", fake)
    records, manifest = diagnostics.collect_recent_logs(window_minutes=30, now=NOW)
    assert manifest["source"] == "journald"
    assert len(records) == 2  # 2 unités
    assert records[0]["message"]["event"] == "JOURNALD.EVENT"


def test_collect_recent_logs_explicit_sources(monkeypatch):
    record("STORE.EVENT", ts=NOW - 30)
    monkeypatch.setattr(
        diagnostics,
        "_journalctl",
        lambda args: subprocess.CompletedProcess(args, 0, "", ""),
    )
    records, manifest = diagnostics.collect_recent_logs(
        window_minutes=30, now=NOW, source="journald"
    )
    assert manifest["source"] == "journald"
    assert records == []
    records, manifest = diagnostics.collect_recent_logs(
        window_minutes=30, now=NOW, source="store"
    )
    assert manifest["source"] == "store"
    assert [r["event"] for r in records] == ["STORE.EVENT"]
    with pytest.raises(ValueError):
        diagnostics.collect_recent_logs(source="bogus")


def test_bundle_exports_store_window(tmp_path):
    record("BUNDLE.EVENT", ts=time.time() - 30, ids={"job": 3})
    bundle = tmp_path / "support.zip"
    diagnostics.support_bundle(bundle, logs_window=720)
    import zipfile

    with zipfile.ZipFile(bundle) as z:
        manifest = json.loads(z.read("logs.json"))
        lines = z.read("logs.jsonl").decode().splitlines()
    assert manifest["source"] == "store"
    assert manifest["window_minutes"] == 720
    assert manifest["retention"] == {
        "max_age_s": metro.LOG_RETENTION_S,
        "max_entries": metro.LOG_MAX_ENTRIES,
    }
    events = [json.loads(line)["event"] for line in lines]
    assert "BUNDLE.EVENT" in events


def test_default_window_covers_full_retention():
    assert diagnostics.DEFAULT_LOGS_WINDOW_MINUTES * 60 == metro.LOG_RETENTION_S
    assert diagnostics.MAX_LOGS_LINES == metro.LOG_MAX_ENTRIES


def test_llm_preanalysis_aggregated_and_redacted():
    record("JOB.FAILED", ts=NOW - 60, error_code="TINY.TIMEOUT")
    record("JOB.FAILED", ts=NOW - 30, error_code="TINY.TIMEOUT")
    record("CAPTURE.TRACK_ERROR", ts=NOW - 10, ids={"track": "alsa_input.usb-XXX"})
    report = diagnostics.build_llm_preanalysis(now=NOW)
    assert report["kind"] == "ambient.llm_preanalysis"
    assert report["counts"]["by_event"]["JOB.FAILED"] == 2
    assert report["counts"]["by_error_code"]["TINY.TIMEOUT"] == 2
    assert report["privacy"] == "agrege-expurge"
    # Aucun message brut, aucun nom de périphérique, aucun identifiant.
    blob = json.dumps(report, ensure_ascii=False)
    assert "alsa_input" not in blob
    assert '"track":' not in blob
    assert report["anomalies"]


def test_cli_doctor_llm_requires_consent(monkeypatch, capsys):
    from ambient import __main__ as cli

    monkeypatch.setattr(sys, "argv", ["ambient", "doctor", "--llm"])
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert "allow_diagnostic" in str(err.value.code)


def test_cli_doctor_llm_with_consent(monkeypatch, capsys, tmp_path):
    from ambient import __main__ as cli

    with store.db(True) as d:
        d.execute(
            "update config set value=? where id=1",
            (Settings(allow_diagnostic=True).model_dump_json(),),
        )
    record("JOB.COMPLETED", ts=time.time() - 10)
    monkeypatch.setattr(sys, "argv", ["ambient", "doctor", "--llm"])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["kind"] == "ambient.llm_preanalysis"
    assert report["counts"]["by_event"]["JOB.COMPLETED"] == 1

    out = tmp_path / "preanalysis.json"
    monkeypatch.setattr(sys, "argv", ["ambient", "doctor", "--llm", "--out", str(out)])
    cli.main()
    assert json.loads(out.read_text())["kind"] == "ambient.llm_preanalysis"


def test_api_middleware_logs_request():
    client = TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )
    response = client.get("/api/v1/settings")
    assert response.status_code == 200
    records, _ = metro.collect(now=time.time() + 60)
    api_records = [r for r in records if r["event"] == "API.REQUEST"]
    assert api_records, "requête API non journalisée"
    r = api_records[-1]
    assert r["method"] == "GET"
    assert r["route"] == "/api/v1/settings"
    assert r["status_code"] == 200
    assert r["duration_ms"] >= 0
    # Jamais de chemin brut ni de corps dans le record.
    assert "path" not in r


def test_sample_system_metrics_emits_event():
    metro.sample_system_metrics()
    records, _ = metro.collect(now=time.time() + 60)
    metrics = [r for r in records if r["event"] == "METRIC.SYSTEM"]
    assert len(metrics) == 1
    assert metrics[0]["rss_bytes"] > 0
    assert "jobs_pending" in metrics[0]


def test_stderr_meter_counts_only():
    meter = metro.StderrMeter()
    meter.feed(b"ligne 1\nligne 2\n")
    meter.feed(b"partielle")
    assert meter.bytes == len(b"ligne 1\nligne 2\npartielle")
    assert meter.lines == 2
    # Rien à journaliser tant que le flux est vide.
    silent = metro.StderrMeter()
    silent.log("proc", "test", 0)
    records, _ = metro.collect(now=time.time() + 60)
    assert not [r for r in records if r["event"] == "PROCESS.STDERR"]
    # Compteurs seuls : le texte natif n'apparaît nulle part.
    meter.log("proc", "test", 1)
    records, _ = metro.collect(now=time.time() + 60)
    events = [r for r in records if r["event"] == "PROCESS.STDERR"]
    assert len(events) == 1
    blob = json.dumps(events[0], ensure_ascii=False)
    assert "ligne 1" not in blob
    assert events[0]["stderr_bytes"] == meter.bytes
    assert events[0]["stderr_lines"] == 2
    assert events[0]["returncode"] == 1


def test_stderr_meter_drain_reads_stream():
    import io

    meter = metro.StderrMeter()
    meter.drain(io.BytesIO(b"a\nb\nc\n"))
    assert meter.lines == 3
    assert meter.bytes == 6


def test_write_errors_counted_on_failure(monkeypatch):
    before = metro.write_errors()

    def boom():
        raise OSError("disque plein")

    monkeypatch.setattr(metro, "_db", boom)
    metro.record_event({"event": "X"}, now=NOW)
    assert metro.write_errors() == before + 1
    # La panne du store ne lève jamais.
    records, manifest = metro.collect(now=NOW)
    assert manifest["status"] == "error"
