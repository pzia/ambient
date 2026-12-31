"""Tests de l'adaptateur Parakeet TDT 0.6B v3 (#87, isolement #107).

Le runtime natif sherpa-onnx est isolée dans un worker subprocess. Les tests
injectent un **faux sherpa_onnx** via PYTHONPATH du worker : ils vérifient le
vrai chemin IPC subprocess (persistance, déchargement, crash isolé et
récupérable), l'intégration à la file de jobs et le refus des finales vides
sur parole (#76).
"""

import os
import uuid

import pytest

from ambient import api, audio, jobs, parakeet, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)
SILENCE = pcm_frame(0)

MODEL_FILES = (
    "encoder.int8.onnx",
    "decoder.int8.onnx",
    "joiner.int8.onnx",
    "tokens.txt",
)

FAKE_SHERPA_SOURCE = """
import os
import signal


def _log(entry):
    path = os.environ.get("PARAKEET_FAKE_LOG")
    if path:
        with open(path, "a") as f:
            f.write(entry + "\\n")


class _Result:
    def __init__(self, text):
        self.text = text


class _Stream:
    def __init__(self, text):
        self.result = _Result(text)

    def accept_waveform(self, rate, samples):
        self.rate = rate
        self.samples = samples


class _Recognizer:
    def create_stream(self):
        return _Stream(os.environ.get("PARAKEET_FAKE_TEXT", ""))

    def decode_stream(self, stream):
        if os.environ.get("PARAKEET_FAKE_CRASH"):
            os.kill(os.getpid(), signal.SIGKILL)  # crash natif simulé
        _log("decode")


class OfflineRecognizer:
    @staticmethod
    def from_transducer(**kwargs):
        _log("load")
        return _Recognizer()
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    parakeet.unload()
    yield
    parakeet.unload()


@pytest.fixture
def fake_runtime(tmp_path, monkeypatch):
    """Faux sherpa_onnx visible du parent (available) et du worker (PYTHONPATH)."""
    fake_dir = tmp_path / "fake_runtime"
    fake_dir.mkdir()
    (fake_dir / "sherpa_onnx.py").write_text(FAKE_SHERPA_SOURCE)
    log = tmp_path / "fake.log"
    monkeypatch.setenv("PARAKEET_FAKE_LOG", str(log))
    monkeypatch.setenv("PARAKEET_FAKE_TEXT", "parakeet texte")
    monkeypatch.syspath_prepend(str(fake_dir))
    existing = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv(
        "PYTHONPATH", str(fake_dir) + (os.pathsep + existing if existing else "")
    )
    d = parakeet.model_dir()
    d.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        (d / name).write_bytes(b"fixture")
    yield log


def test_available_requires_model_and_runtime(tmp_path, monkeypatch):
    assert not parakeet.available()  # ni modèle ni runtime
    d = parakeet.model_dir()
    d.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        (d / name).write_bytes(b"fixture")
    assert not parakeet.available()  # modèle présent, runtime absent
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    (fake_dir / "sherpa_onnx.py").write_text(FAKE_SHERPA_SOURCE)
    monkeypatch.syspath_prepend(str(fake_dir))
    assert parakeet.available()


def test_worker_persistent_loads_once(fake_runtime):
    """Deux transcriptions : le recognizer n'est chargé qu'une fois dans le worker."""
    pcm = SPEECH * 25
    assert parakeet.transcribe(pcm) == "parakeet texte"
    assert parakeet.transcribe(pcm) == "parakeet texte"
    entries = fake_runtime.read_text().splitlines()
    assert entries.count("load") == 1
    assert entries.count("decode") == 2


def test_unload_if_idle(fake_runtime):
    """Le worker est arrêté après IDLE_UNLOAD_S d'inactivité."""
    parakeet.transcribe(SPEECH * 25)
    assert parakeet._proc is not None
    assert not parakeet.unload_if_idle(now=parakeet._last_used + 10)
    assert parakeet._proc is not None
    assert parakeet.unload_if_idle(now=parakeet._last_used + parakeet.IDLE_UNLOAD_S + 1)
    assert parakeet._proc is None


def test_unload_immediate(fake_runtime):
    parakeet.transcribe(SPEECH * 25)
    assert parakeet._proc is not None
    parakeet.unload()
    assert parakeet._proc is None


def test_worker_crash_between_requests_recovers(fake_runtime):
    """Un worker mort est détecté et relancé : le core survit (#107)."""
    assert parakeet.transcribe(SPEECH * 25) == "parakeet texte"
    proc = parakeet._proc
    proc.kill()
    proc.wait(timeout=5)
    assert parakeet.transcribe(SPEECH * 25) == "parakeet texte"
    assert parakeet._proc is not None and parakeet._proc.pid != proc.pid


def test_worker_crash_during_request_is_isolated(fake_runtime, monkeypatch):
    """Un crash natif pendant la requête est isolé : erreur bornée, reprise possible."""
    monkeypatch.setenv("PARAKEET_FAKE_CRASH", "1")
    with pytest.raises(RuntimeError, match="WORKER_CRASH"):
        parakeet.transcribe(SPEECH * 25)
    assert parakeet._proc is None  # worker nettoyé, core intact
    monkeypatch.delenv("PARAKEET_FAKE_CRASH")
    assert parakeet.transcribe(SPEECH * 25) == "parakeet texte"


@pytest.fixture
def parakeet_job(fake_runtime, monkeypatch):
    api.configure(Settings(profiles=["parakeet"], idle_seconds=0))
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    aid = uuid.uuid4().hex
    audio.save(SPEECH * 25, "mic", 1, aid=aid)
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
    monkeypatch.setenv("PARAKEET_FAKE_TEXT", "")
    parakeet.unload()  # force le worker à recharger avec le nouvel environnement
    for count, state in enumerate(["pending", "pending", "failed"], 1):
        assert jobs.step() and not jobs.step()
        with store.db(True) as d:
            job = d.execute("select * from jobs").fetchone()
            assert job["state"] == state
            assert job["tries"] == count
            assert job["result"] is None
            d.execute("update jobs set due=0")


def test_parakeet_empty_final_on_silence_is_valid(fake_runtime, monkeypatch):
    """Silence réel + finale vide -> completed valide."""
    monkeypatch.setenv("PARAKEET_FAKE_TEXT", "")
    api.configure(Settings(profiles=["parakeet"], idle_seconds=0))
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    aid = uuid.uuid4().hex
    audio.save(SILENCE * 25, "mic", 1, aid=aid)
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert job["result"] == ""
