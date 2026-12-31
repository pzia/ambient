"""Exposition des codes d'erreur stables de jobs dans doctor et le bundle (#137).

Suite de #147 : codes stables et événement terminal JOB.FAILED sont journalisés ;
cette couche les persiste dans runtime pour que le diagnostic et le support
bundle restent exploitables après rotation du journal JSONL éphémère.
"""

import json
import subprocess
import zipfile

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, audio, diagnostics, jobs, store
from ambient.api_models import DoctorResponse
from ambient.diagnostics import doctor, support_bundle


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()


def make_job(monkeypatch, error):
    """Asset + job pending, infer qui lève ``error`` à chaque appel."""
    monkeypatch.setattr(jobs, "available", lambda *a: True)
    monkeypatch.setattr(jobs, "admission", lambda _: "OK")
    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)

    def boom(j, threads):
        raise error

    monkeypatch.setattr(jobs, "infer", boom)


def runtime_value(key):
    with store.db() as d:
        row = d.execute("select value from runtime where key=?", (key,)).fetchone()
    return row[0] if row else None


def fake_journalctl(monkeypatch):
    def fake(args):
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(diagnostics, "_journalctl", fake)


def test_native_exit_code_persisted_and_exposed(monkeypatch):
    make_job(monkeypatch, jobs.TinyNativeExit(1))
    assert jobs.step()
    assert runtime_value("job-error-count:TINY.NATIVE_EXIT") == "1"
    last = json.loads(runtime_value("job-last-error"))
    assert last["code"] == "TINY.NATIVE_EXIT"
    assert last["attempt"] == 1
    assert last["profile"] == "tiny"
    report = doctor()
    assert report["job_errors"]["by_code"] == {"TINY.NATIVE_EXIT": 1}
    assert report["job_errors"]["last"]["code"] == "TINY.NATIVE_EXIT"
    assert report["job_errors"]["last"]["attempt"] == 1


def test_terminal_failure_counted_per_attempt(monkeypatch):
    """Trois tentatives en timeout : compteur 3, dernier attempt 3, job failed
    avec tries=3 (distribution exposée dans doctor)."""
    make_job(monkeypatch, jobs.TinyTimeout())
    for expected in (1, 2, 3):
        with store.db(True) as d:
            d.execute("update jobs set due=0")
        assert jobs.step()
        assert runtime_value("job-error-count:TINY.TIMEOUT") == str(expected)
    with store.db() as d:
        row = d.execute("select state,tries from jobs").fetchone()
        assert row["state"] == "failed" and row["tries"] == 3
    last = json.loads(runtime_value("job-last-error"))
    assert last["attempt"] == 3
    report = doctor()
    assert report["job_errors"]["by_code"] == {"TINY.TIMEOUT": 3}
    assert report["job_errors"]["failed_tries"] == {"3": 1}


def test_generic_error_never_leaks_message(monkeypatch):
    """Exception générique au message sensible : seul le code stable est
    persisté, jamais str(exc) ni chemin privé."""
    make_job(monkeypatch, RuntimeError("/home/prive/secret token=abc123"))
    assert jobs.step()
    raw = runtime_value("job-last-error")
    assert "/home/prive" not in raw and "abc123" not in raw
    assert json.loads(raw)["code"] == "JOB.INFER_ERROR"
    assert runtime_value("job-error-count:JOB.INFER_ERROR") == "1"


def test_empty_transcript_code_persisted(monkeypatch):
    make_job(monkeypatch, jobs.EmptyTranscript(events=[{"text": "partiel"}]))
    assert jobs.step()
    assert runtime_value("job-error-count:TINY.EMPTY_TRANSCRIPT") == "1"
    # Les partiels restent préservés pour diagnostic (#76).
    with store.db() as d:
        events = d.execute("select events from jobs").fetchone()[0]
        assert "partiel" in events


def test_doctor_empty_shape_and_api_validation():
    report = doctor()
    assert report["job_errors"] == {"by_code": {}, "last": None, "failed_tries": {}}
    DoctorResponse.model_validate(report)
    client = TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )
    body = client.get("/api/v1/status").json()
    assert body["job_errors"] == {"by_code": {}, "last": None, "failed_tries": {}}


def test_bundle_exposes_job_errors_without_private_data(monkeypatch, tmp_path):
    """Le bundle expose les codes stables sans jamais fuiter le message
    d'exception (chemin privé, secret)."""
    make_job(monkeypatch, RuntimeError("/home/prive/secret token=abc123"))
    assert jobs.step()
    fake_journalctl(monkeypatch)
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        content = b"".join(z.read(n) for n in z.namelist()).decode()
        report = json.loads(z.read("doctor.json"))
    assert report["job_errors"]["by_code"] == {"JOB.INFER_ERROR": 1}
    assert report["job_errors"]["last"]["code"] == "JOB.INFER_ERROR"
    assert report["job_errors"]["last"]["attempt"] == 1
    assert "/home/prive" not in content
    assert "abc123" not in content
