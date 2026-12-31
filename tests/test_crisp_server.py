"""Tests du worker persistant CrispASR (#77).

Vérifie le cycle de vie du serveur loopback (démarrage unique, arrêt,
inactivité, reprise), le POST /v1/audio/transcriptions et le mapping de la
réponse verbose_json vers les events Ambient. HTTP et processus sont mockés.
"""

import pytest

from ambient import api, crisp_server, jobs, parakeet, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)

VERBOSE = {
    "text": "bonjour monde",
    "segments": [
        {
            "text": "bonjour monde",
            "words": [
                {"word": "bonjour", "start": 0.0, "end": 0.5},
                {"word": "monde", "start": 0.6, "end": 1.0},
            ],
        }
    ],
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    crisp_server.stop()
    yield
    crisp_server.stop()


class FakeProc:
    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


def fake_response(payload):
    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    return R()


def test_start_is_persistent_and_loopback(monkeypatch):
    """Le serveur est lancé en loopback sur un port dynamique, une seule fois."""
    procs = []

    def fake_popen(cmd, **kw):
        proc = FakeProc(cmd)
        proc.env = kw.get("env", {})
        procs.append(proc)
        return proc

    monkeypatch.setattr(crisp_server.sp, "Popen", fake_popen)
    monkeypatch.setattr(crisp_server, "_wait_ready", lambda timeout=60: None)
    crisp_server.start("nano", 2)
    crisp_server.start("nano", 2)  # même profil : pas de rechargement
    assert len(procs) == 1
    cmd = procs[0].cmd
    assert "--server" in cmd
    assert "127.0.0.1" in cmd
    assert "prlimit" in cmd and "nice" in cmd  # enveloppe de ressources (#107)
    port = cmd[cmd.index("--port") + 1]
    assert port.isdigit() and int(port) > 0  # port dynamique, pas de fixe
    assert procs[0].env.get("CRISPASR_API_KEYS")  # jeton transmis au serveur
    crisp_server.stop()
    assert procs[0].terminated


def test_stop_if_idle(monkeypatch):
    procs = []
    monkeypatch.setattr(
        crisp_server.sp, "Popen", lambda cmd, **kw: procs.append(FakeProc(cmd)) or procs[-1]
    )
    monkeypatch.setattr(crisp_server, "_wait_ready", lambda timeout=60: None)
    crisp_server.start("nano", 2)
    assert not crisp_server.stop_if_idle(now=crisp_server._last_used + 10)
    assert crisp_server.stop_if_idle(now=crisp_server._last_used + crisp_server.IDLE_STOP_S + 1)
    assert procs[0].terminated


def test_transcribe_posts_verbose(monkeypatch, tmp_path):
    calls = {}
    monkeypatch.setattr(crisp_server, "start", lambda profile, threads=2: None)
    monkeypatch.setattr(crisp_server, "_port", 8077, raising=False)
    monkeypatch.setattr(crisp_server, "_token", "test-token", raising=False)

    class FakeClient:
        def __init__(self, **kw):
            calls["client_kw"] = kw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, files=None, data=None, headers=None, **kw):
            calls["url"] = url
            calls["data"] = data
            calls["headers"] = headers
            calls["file"] = files["file"][1].read()
            return fake_response(VERBOSE)

    monkeypatch.setattr(crisp_server.httpx, "Client", FakeClient)
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFFfake")
    data = crisp_server.transcribe(wav, "nano")
    assert data["text"] == "bonjour monde"
    assert calls["url"].endswith("/v1/audio/transcriptions")
    assert calls["data"]["response_format"] == "verbose_json"
    assert calls["data"]["word_timestamps"] == "true"
    assert calls["file"] == b"RIFFfake"
    assert calls["client_kw"].get("trust_env") is False  # proxies désactivés (#107)
    assert calls["headers"]["Authorization"] == "Bearer test-token"


def test_infer_crisp_server_maps_verbose(monkeypatch, tmp_path):
    monkeypatch.setattr(crisp_server, "transcribe", lambda wav, profile, threads=2: VERBOSE)
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    j = {"id": 1, "asset": "a", "profile": "nano", "sha": "x"}
    text, events = jobs._infer_crisp_server(j, tmp_path / "a.wav", "nano", 2)
    assert text == "bonjour monde"
    assert events[0]["text"] == "bonjour monde"
    assert events[0]["words"][0] == {
        "text": "bonjour",
        "offsets": {"from": 0, "to": 500},
    }
    assert events[0]["words"][1]["offsets"] == {"from": 600, "to": 1000}


def test_infer_crisp_server_crash_restarts(monkeypatch, tmp_path):
    """En cas d'erreur HTTP, le serveur est arrêté (reprise au prochain appel)."""
    stopped = []
    monkeypatch.setattr(
        crisp_server,
        "transcribe",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    monkeypatch.setattr(crisp_server, "stop", lambda: stopped.append(True))
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    j = {"id": 1, "asset": "a", "profile": "nano", "sha": "x"}
    with pytest.raises(RuntimeError):
        jobs._infer_crisp_server(j, tmp_path / "a.wav", "nano", 2)
    assert stopped == [True]


def test_step_calls_parakeet_unload_if_idle(monkeypatch):
    """#107 : le déchargement Parakeet après inactivité est planifié dans step()."""
    calls = []
    monkeypatch.setattr(
        parakeet, "unload_if_idle", lambda now=None: calls.append(True) or False
    )
    monkeypatch.setattr(crisp_server, "stop_if_idle", lambda now=None: False)
    jobs.step()
    assert calls


def test_step_with_crisp_server_enabled(monkeypatch, tmp_path):
    """Bout en bout : crisp_server activé, job nano complété via le serveur."""
    monkeypatch.setattr(crisp_server, "transcribe", lambda wav, profile, threads=2: VERBOSE)
    monkeypatch.setattr(crisp_server, "stop_if_idle", lambda now=None: False)
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    api.configure(Settings(profiles=["nano"], idle_seconds=0, crisp_server=True))
    import hashlib
    import uuid

    models = store.root() / "models"
    models.mkdir(exist_ok=True)
    (models / "nano.gguf").write_bytes(b"fixture")
    monkeypatch.setitem(jobs.HASH, "nano.gguf", hashlib.sha256(b"fixture").hexdigest())
    cli = models / "crispasr"
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o700)
    from ambient import audio

    aid = uuid.uuid4().hex
    audio.save(SPEECH * 25, "mic", 1, aid=aid)
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert job["result"] == "bonjour monde"
        events = __import__("json").loads(job["events"])
        assert events[0]["words"][0]["offsets"] == {"from": 0, "to": 500}
