"""Tests des journaux structurés expurgés (#96, skill ambient-logging)."""

import json

import pytest

from ambient import observability
from ambient.observability import log_event


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def emit(capsys, *args, **kwargs):
    log_event(*args, **kwargs)
    out = capsys.readouterr().err
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1
    return json.loads(lines[0]), out


def test_record_fields(capsys):
    rec, _ = emit(
        capsys,
        "JOB.COMPLETED",
        component="jobs",
        ids={"job": 7, "asset": "a" * 32, "sid": 3, "profile": "tiny"},
        duration_ms=1234.56,
    )
    assert rec["event"] == "JOB.COMPLETED"
    assert rec["level"] == "info"
    assert rec["component"] == "jobs"
    assert rec["version"] == observability.VERSION
    assert rec["timestamp"].endswith("+00:00")
    assert rec["ids"] == {"job": 7, "asset": "a" * 32, "sid": 3, "profile": "tiny"}
    assert rec["duration_ms"] == 1234.6


def test_sensitive_keys_redacted(capsys):
    rec, raw = emit(
        capsys,
        "TEST.EVENT",
        text="transcription privée",
        result="résultat secret",
        token="abc123",
        authorization="Bearer secret",
        message="erreur avec prompt privé",
        exception="ValueError('clé')",
    )
    for key in ("text", "result", "token", "authorization", "message", "exception"):
        assert rec[key] == "[redacted]"
    assert "transcription privée" not in raw
    assert "abc123" not in raw
    assert "prompt privé" not in raw


def test_sensitive_values_redacted(capsys):
    rec, raw = emit(
        capsys,
        "TEST.EVENT",
        detail="/home/hbernard/.local/share/ambient/hot/db",
        auth="Bearer eyJhbGciOiJIUzI1NiJ9",
        jwt="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIn0.sig",
        note="chemin normal",
    )
    assert rec["detail"] == "[redacted]"
    assert rec["auth"] == "[redacted]"
    assert rec["jwt"] == "[redacted]"
    assert rec["note"] == "chemin normal"
    assert "/home/hbernard" not in raw


def test_recursive_redaction(capsys):
    rec, raw = emit(
        capsys,
        "TEST.EVENT",
        ids={"job": 1, "nested": {"text": "secret", "ok": "visible"}},
        extra=[{"token": "abc"}, "plain"],
    )
    assert rec["ids"]["nested"]["text"] == "[redacted]"
    assert rec["ids"]["nested"]["ok"] == "visible"
    assert rec["extra"][0]["token"] == "[redacted]"
    assert rec["extra"][1] == "plain"
    assert "secret" not in raw
    assert "abc" not in raw


def test_error_code_and_level(capsys):
    rec, _ = emit(
        capsys,
        "JOB.FAILED",
        level="error",
        component="jobs",
        error_code="JOB.INFER_ERROR",
        ids={"job": 9},
    )
    assert rec["level"] == "error"
    assert rec["error_code"] == "JOB.INFER_ERROR"
    assert rec["ids"] == {"job": 9}


def test_job_failure_log_no_secret(tmp_path, monkeypatch, capsys):
    """Un job en échec ne journalise ni le transcript ni le message d'erreur."""
    from ambient import audio, jobs, store

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    secret = "SECRET_TRANSCRIPT_PRIVE"
    monkeypatch.setattr(jobs, "available", lambda *a: True)
    monkeypatch.setattr(jobs, "admission", lambda _: "OK")
    monkeypatch.setattr(
        jobs,
        "infer",
        lambda j, _: (_ for _ in ()).throw(ValueError(secret)),
    )
    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)
    assert jobs.step()
    err = capsys.readouterr().err
    assert secret not in err
    records = [json.loads(line) for line in err.splitlines() if line.strip()]
    retry = [r for r in records if r["event"] == "JOB.RETRY"]
    assert len(retry) == 1
    assert retry[0]["error_code"] == "JOB.INFER_ERROR"
    assert retry[0]["kind"] == "ValueError"
    assert retry[0]["ids"]["profile"] == "tiny"


def test_job_completed_log_no_transcript(tmp_path, monkeypatch, capsys):
    """Un job completed journalise la corrélation sans le texte transcrit."""
    from ambient import audio, jobs, store

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    transcript = "bonjour le monde privé"
    monkeypatch.setattr(jobs, "available", lambda *a: True)
    monkeypatch.setattr(jobs, "admission", lambda _: "OK")
    monkeypatch.setattr(jobs, "infer", lambda j, _: (transcript, []))
    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)
    assert jobs.step()
    err = capsys.readouterr().err
    assert transcript not in err
    records = [json.loads(line) for line in err.splitlines() if line.strip()]
    done = [r for r in records if r["event"] == "JOB.COMPLETED"]
    assert len(done) == 1
    assert done[0]["ids"]["asset"] == "a" * 32
    assert "duration_ms" in done[0]
