"""Tests des profils Whisper small et turbo (#98).

Faux crispasr et modèles factices, sans réseau. Vérifie que les profils
Whisper (.bin, texte seul sans -oj) sont acceptés, disponibles et traitables
par la file de jobs comme les autres moteurs.
"""

import hashlib

import pytest

from ambient import api, audio, jobs, store
from ambient.config import PROFILES, Settings


@pytest.fixture
def whisper(tmp_path, monkeypatch, request):
    profile = request.param
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    models = store.root() / "models"
    models.mkdir(exist_ok=True)
    fname = profile + ".bin"
    (models / fname).write_bytes(b"fixture")
    monkeypatch.setitem(jobs.HASH, fname, hashlib.sha256(b"fixture").hexdigest())
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    cli = models / "crispasr"
    cli.write_text(
        """#!/usr/bin/env python3
import sys
from pathlib import Path
args = sys.argv
assert '-oj' not in args and '-ojf' not in args, 'Whisper: texte seul'
model = Path(args[args.index('-m') + 1])
assert model.name in ('small.bin', 'turbo.bin'), model.name
out = Path(args[args.index('-of') + 1])
out.with_suffix('.txt').write_text('texte whisper ' + model.stem)
"""
    )
    cli.chmod(0o700)
    api.configure(Settings(profiles=[profile], idle_seconds=0))
    pcm = (1000).to_bytes(2, "little", signed=True) * 640 * 25
    audio.save(pcm, "mic", 1)
    return profile


@pytest.mark.parametrize("whisper", ["small", "turbo"], indirect=True)
def test_whisper_profile_completed(whisper):
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["profile"] == whisper
        assert job["state"] == "completed"
        assert job["result"] == f"texte whisper {whisper}"
        assert job["tries"] == 0


@pytest.mark.parametrize("whisper", ["small", "turbo"], indirect=True)
def test_whisper_available(whisper):
    assert jobs.available(whisper, deep=True)


def test_profiles_registry_includes_whisper():
    assert "small" in PROFILES and "turbo" in PROFILES


def test_settings_accepts_whisper_profiles():
    s = Settings.model_validate({"profiles": ["tiny", "small", "turbo"]})
    assert s.profiles == ["tiny", "small", "turbo"]


def test_model_file_naming():
    assert jobs.model_file("small") == "small.bin"
    assert jobs.model_file("turbo") == "turbo.bin"
    assert jobs.model_file("nano") == "nano.gguf"
    assert jobs.model_file("2b") == "2b.gguf"
