"""#137 : codes d'erreur stables et événements terminaux des jobs Tiny.

Faux exécutable Tiny piloté par TINY_TEST, PCM synthétique, sans réseau.
Chaque panne injectée doit produire un code stable et, au bout de 2 tries,
un événement terminal JOB.FAILED avec le numéro de tentative. Aucun stderr
natif n'est journalisé (DEVNULL conservé) : seuls returncode et code sont
exposés, jamais str(exc).
"""

import hashlib
import json
import signal

import pytest

from ambient import api, audio, jobs, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)  # RMS 1000 >= 180 : voiced


FAKE_TINY = """#!/usr/bin/env python3
import json, os, signal, sys, time
case = os.environ.get('TINY_TEST', 'ok')
sys.stdin.buffer.read()
if case == 'ok':
    print(json.dumps([{'type': 'commit', 'words': [
        {'text': 'bonjour', 'start': 0.0, 'end': 0.5}]}]))
elif case == 'exit1':
    sys.exit(1)
elif case == 'sigkill':
    os.kill(os.getpid(), signal.SIGKILL)
elif case == 'badjson':
    print('ceci n est pas du json')
elif case == 'empty':
    pass
elif case == 'slow':
    time.sleep(5)
    print(json.dumps([{'type': 'commit', 'words': [
        {'text': 'trop tard', 'start': 0.0, 'end': 0.5}]}]))
"""


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    models = store.root() / "models"
    models.mkdir(exist_ok=True)
    for name in ("fr-de.tzf", "silero_vad.onnx"):
        (models / name).write_bytes(b"fixture")
        monkeypatch.setitem(jobs.HASH, name, hashlib.sha256(b"fixture").hexdigest())
    cli = models / "tiny"
    cli.write_text(FAKE_TINY)
    cli.chmod(0o700)
    digest = hashlib.sha256(cli.read_bytes()).hexdigest()
    (models / "tiny.sha256").write_text(f"{digest}  tiny\n")
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    api.configure(Settings(profiles=["tiny"], idle_seconds=0))
    return models


def run_until_terminal(monkeypatch, capsys, case, tries=3):
    """Joue les tries jusqu'à l'état terminal et retourne (job, events, raw)."""
    monkeypatch.setenv("TINY_TEST", case)
    audio.save(SPEECH * 25, "mic", 1)
    capsys.readouterr()  # purge l'initialisation
    for _ in range(tries):
        assert jobs.step()
        assert not jobs.step()  # due dans 10 s : pas de second job immédiatement
        # Force l'échéance pour rejouer le même job.
        with store.db(True) as d:
            d.execute("update jobs set due=0 where state='pending'")
    raw = capsys.readouterr().err
    events = [
        json.loads(line) for line in raw.splitlines() if line.strip().startswith("{")
    ]
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
    return job, events, raw


def test_native_exit_code_and_terminal_failed(tiny, monkeypatch, capsys):
    job, events, _raw = run_until_terminal(monkeypatch, capsys, "exit1")
    assert job["state"] == "failed"
    assert job["tries"] == 3
    terminal = [e for e in events if e["event"] == "JOB.FAILED"]
    assert len(terminal) == 1
    assert terminal[0]["error_code"] == "TINY.NATIVE_EXIT"
    assert terminal[0]["returncode"] == 1
    assert terminal[0]["attempt"] == 3
    retries = [e for e in events if e["event"] == "JOB.RETRY"]
    assert [r["attempt"] for r in retries] == [1, 2]
    assert all(r["error_code"] == "TINY.NATIVE_EXIT" for r in retries)
    assert all(r["returncode"] == 1 for r in retries)


def test_sigkill_returncode_is_stable(tiny, monkeypatch, capsys):
    job, events, _raw = run_until_terminal(monkeypatch, capsys, "sigkill")
    assert job["state"] == "failed"
    terminal = [e for e in events if e["event"] == "JOB.FAILED"]
    assert terminal[0]["error_code"] == "TINY.NATIVE_EXIT"
    assert terminal[0]["returncode"] == -signal.SIGKILL


def test_invalid_json_has_stable_code(tiny, monkeypatch, capsys):
    job, events, _raw = run_until_terminal(monkeypatch, capsys, "badjson")
    assert job["state"] == "failed"
    terminal = [e for e in events if e["event"] == "JOB.FAILED"]
    assert terminal[0]["error_code"] == "TINY.INVALID_JSON"
    assert terminal[0]["attempt"] == 3


def test_empty_transcript_keeps_its_code(tiny, monkeypatch, capsys):
    job, events, _raw = run_until_terminal(monkeypatch, capsys, "empty")
    assert job["state"] == "failed"
    terminal = [e for e in events if e["event"] == "JOB.FAILED"]
    assert terminal[0]["error_code"] == "TINY.EMPTY_TRANSCRIPT"


def test_timeout_has_stable_code(tiny, monkeypatch, capsys):
    # Avance le monotonic factice pour dépasser le deadline de 180 s.
    counter = {"v": 0}

    def fake_monotonic():
        counter["v"] += 100
        return counter["v"]

    monkeypatch.setattr(jobs.time, "monotonic", fake_monotonic)
    job, events, _raw = run_until_terminal(monkeypatch, capsys, "slow", tries=1)
    assert job["state"] == "pending"
    retries = [e for e in events if e["event"] == "JOB.RETRY"]
    assert retries[0]["error_code"] == "TINY.TIMEOUT"
    assert retries[0]["attempt"] == 1


def test_no_private_text_in_logs(tiny, monkeypatch, capsys):
    """Les logs d'erreur ne journalisent pas str(exc) ni le stderr natif.

    Le nom de classe Python (kind) et le code stable sont autorisés ; le
    message de l'exception ne l'est jamais (#137).
    """
    job, events, raw = run_until_terminal(monkeypatch, capsys, "exit1", tries=1)
    assert "TINY.NATIVE_EXIT" in raw
    # str(exc) (« native exit ») n'apparaît pas, seulement le code stable.
    assert "native exit" not in raw
    retry = [e for e in events if e["event"] == "JOB.RETRY"]
    assert retry[0]["error_code"] == "TINY.NATIVE_EXIT"
    assert "returncode" in retry[0]
