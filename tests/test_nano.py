"""Contrat du worker Nano. Faux exécutable et PCM synthétique, sans réseau."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from ambient import api, audio, core, jobs, store
from ambient.config import Settings


@pytest.fixture
def nano(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    models = store.root() / "models"
    models.mkdir(exist_ok=True)
    (models / "nano.gguf").write_bytes(b"fixture")
    monkeypatch.setitem(jobs.HASH, "nano.gguf", hashlib.sha256(b"fixture").hexdigest())
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    cli = models / "crispasr"
    cli.write_text(
        """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv
assert '-ojf' in args and '--no-gpu' in args
assert args[args.index('-l') + 1] == 'fr'
assert Path(args[args.index('-f') + 1]).read_bytes().startswith(b'RIFF')
assert Path(args[args.index('-m') + 1]).name == 'nano.gguf'
assert os.environ['OPENBLAS_NUM_THREADS'] == '1'
assert os.environ['OMP_NUM_THREADS'] == args[args.index('-t') + 1] == '2'
mode = args[args.index('--transcript-mode') + 1]
case = os.environ.get('NANO_TEST')
if case == 'error':
    sys.exit(2)
out = Path(args[args.index('-of') + 1])
text = '  ' if case == 'empty' else 'test ' + mode
word = {'text': 'test', 'offsets': {'from': 0, 'to': 300}}
events = [] if case == 'missing' else [{'text': text, 'words': [word]}]
out.with_suffix('.txt').write_text(text)
out.with_suffix('.json').write_text(json.dumps({'transcription': events}))
"""
    )
    cli.chmod(0o700)
    assert api.config().profiles == ["tiny"]
    assert api.config().nano_mode == "verbatim"
    api.configure(Settings(profiles=["nano"], idle_seconds=0))
    return audio.save(b"\x00\x01" * 16000, "mic", 1)


@pytest.mark.parametrize("mode", ["verbatim", "clean"])
def test_nano_worker(nano, mode):
    api.configure(Settings(profiles=["nano"], nano_mode=mode, idle_seconds=0))
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert core.session(d, nano)["body"] == job["result"] == "test " + mode
        event = json.loads(job["events"])[0]
        assert event["nano_mode"] == mode
        assert event["words"][0]["offsets"] == {"from": 0, "to": 300}


@pytest.mark.parametrize("case", ["empty", "missing", "error"])
def test_nano_failure_retries_without_committing(nano, monkeypatch, case):
    monkeypatch.setenv("NANO_TEST", case)
    for count, state in enumerate(["pending", "pending", "failed"], 1):
        assert jobs.step() and not jobs.step()
        with store.db(True) as d:
            row = d.execute("select state,tries,result,events from jobs").fetchone()
            assert tuple(row) == (state, count, None, None)
            assert d.execute("select done from assets").fetchone()[0] is None
            assert core.session(d, nano)["body"] == ""
            d.execute("update jobs set due=0")


def test_nano_mode_is_validated():
    with pytest.raises(ValidationError):
        Settings.model_validate({"nano_mode": "unknown"})
