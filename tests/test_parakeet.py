"""Tests de l'adaptateur Parakeet TDT 0.6B v3 (#87).

sherpa_onnx est mocké (module factice) : vérifie le worker persistant
(chargement unique, déchargement après inactivité), l'intégration à la file
de jobs et le refus des finales vides sur parole (#76).
"""

import sys
import types

import pytest

from ambient import api, jobs, parakeet, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)
SILENCE = pcm_frame(0)


class FakeStream:
    def __init__(self, text: str):
        self.result = types.SimpleNamespace(text=text)

    def accept_waveform(self, rate, samples):
        self.rate = rate
        self.samples = samples


class FakeRecognizer:
    def __init__(self, text: str, counter: dict):
        self.text = text
        self.counter = counter

    def create_stream(self):
        return FakeStream(self.text)

    def decode_stream(self, stream):
        self.counter["decodes"] += 1


def install_fake_sherpa(monkeypatch, text: str = "parakeet texte"):
    """Installe un faux module sherpa_onnx et retourne le compteur d'appels."""
    counter = {"loads": 0, "decodes": 0}

    class FakeOfflineRecognizer:
        @staticmethod
        def from_transducer(**kwargs):
            counter["loads"] += 1
            return FakeRecognizer(text, counter)

    module = types.ModuleType("sherpa_onnx")
    module.OfflineRecognizer = FakeOfflineRecognizer
    monkeypatch.setitem(sys.modules, "sherpa_onnx", module)
    return counter


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    parakeet.unload()
    d = parakeet.model_dir()
    d.mkdir(parents=True, exist_ok=True)
    for name in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"):
        (d / name).write_bytes(b"fixture")
    yield
    parakeet.unload()


def test_available_requires_model_and_runtime(monkeypatch):
    assert not parakeet.available()  # sherpa_onnx absent
    install_fake_sherpa(monkeypatch)
    assert parakeet.available()


def test_worker_persistent_loads_once(monkeypatch):
    """Deux transcriptions successives : le recognizer n'est chargé qu'une fois."""
    counter = install_fake_sherpa(monkeypatch)
    pcm = SPEECH * 25
    assert parakeet.transcribe(pcm) == "parakeet texte"
    assert parakeet.transcribe(pcm) == "parakeet texte"
    assert counter["loads"] == 1
    assert counter["decodes"] == 2


def test_unload_if_idle(monkeypatch):
    """Le recognizer est déchargé après IDLE_UNLOAD_S d'inactivité."""
    install_fake_sherpa(monkeypatch)
    parakeet.transcribe(SPEECH * 25)
    assert parakeet._recognizer is not None
    # Pas encore inactif : pas de déchargement.
    assert not parakeet.unload_if_idle(now=parakeet._last_used + 10)
    assert parakeet._recognizer is not None
    # Inactivité > IDLE_UNLOAD_S : déchargement.
    assert parakeet.unload_if_idle(now=parakeet._last_used + parakeet.IDLE_UNLOAD_S + 1)
    assert parakeet._recognizer is None


def test_unload_immediate(monkeypatch):
    install_fake_sherpa(monkeypatch)
    parakeet.transcribe(SPEECH * 25)
    parakeet.unload()
    assert parakeet._recognizer is None


@pytest.fixture
def parakeet_job(tmp_path, monkeypatch):
    install_fake_sherpa(monkeypatch)
    api.configure(Settings(profiles=["parakeet"], idle_seconds=0))
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    import uuid

    pcm = SPEECH * 25
    aid = uuid.uuid4().hex
    from ambient import audio

    audio.save(pcm, "mic", 1, aid=aid)
    return aid


def test_step_parakeet_completed(parakeet_job):
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["profile"] == "parakeet"
        assert job["state"] == "completed"
        assert job["result"] == "parakeet texte"


def test_parakeet_empty_final_on_speech_is_not_validated(parakeet_job, monkeypatch):
    """Finale vide sur parole -> EmptyTranscript, pas de completed (#76)."""
    install_fake_sherpa(monkeypatch, text="")
    parakeet.unload()
    for count, state in enumerate(["pending", "pending", "failed"], 1):
        assert jobs.step() and not jobs.step()
        with store.db(True) as d:
            job = d.execute("select * from jobs").fetchone()
            assert job["state"] == state
            assert job["tries"] == count
            assert job["result"] is None
            d.execute("update jobs set due=0")


def test_parakeet_empty_final_on_silence_is_valid(monkeypatch):
    """Silence réel + finale vide -> completed valide."""
    install_fake_sherpa(monkeypatch, text="")
    api.configure(Settings(profiles=["parakeet"], idle_seconds=0))
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    import uuid

    from ambient import audio

    aid = uuid.uuid4().hex
    audio.save(SILENCE * 25, "mic", 1, aid=aid)
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert job["result"] == ""
