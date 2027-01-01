"""#137 : événements structurés du preview Live et reprise après terminaison.

Faux binaire Tiny piloté par PREVIEW_TEST, PCM synthétique, sans réseau.
Vérifie PREVIEW.STARTED/STOPPED/TIMEOUT/ERROR avec codes stables, l absence
de str(exc) dans les journaux, et la réarmement de started qui permet une
reprise au prochain feed.
"""

import hashlib
import json
import time

import pytest

from ambient import api, live, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)


FAKE_TINY = """#!/usr/bin/env python3
import json, os, sys, time
case = os.environ.get('PREVIEW_TEST', 'ok')
while True:
    data = sys.stdin.buffer.read(1280)
    if not data:
        break
    if case == 'ok':
        print(json.dumps([{'type': 'commit', 'words': [
            {'text': 'bonjour', 'start': 0.0, 'end': 0.5}]}]), flush=True)
    elif case == 'badjson':
        print('pas du json', flush=True)
    elif case == 'slow':
        time.sleep(30)
"""


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    from ambient import jobs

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
    api.configure(Settings(profiles=["tiny"], live=True, idle_seconds=0))
    # Ressources déterministes : le budget machine ne doit pas floquer les tests.
    monkeypatch.setattr(live.resources, "acquire", lambda *a: object())
    monkeypatch.setattr(live.resources, "attach", lambda *a: None)
    monkeypatch.setattr(live.resources, "release", lambda *a: None)
    return models


def read_events(capfd):
    raw = capfd.readouterr().err
    return [json.loads(line) for line in raw.splitlines() if line.strip().startswith("{")]


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_preview_started_and_stopped_on_close(tiny, monkeypatch, capfd):
    monkeypatch.setenv("PREVIEW_TEST", "ok")
    capfd.readouterr()
    preview = live.Preview(start=time.time())
    preview.feed(SPEECH)
    assert wait_for(lambda: preview.started)
    # Laisse le thread consommer la frame et repasser dans frames.get()
    # avant de fermer, pour observer PREVIEW.STOPPED reason=closed.
    assert wait_for(lambda: preview.frames.qsize() == 0)
    time.sleep(0.3)
    preview.close()
    assert wait_for(lambda: not preview.started)
    events = read_events(capfd)
    names = [e["event"] for e in events]
    assert "PREVIEW.STARTED" in names
    stopped = [e for e in events if e["event"] == "PREVIEW.STOPPED"]
    assert stopped and stopped[-1]["reason"] == "closed"


def test_preview_restarts_after_inactivity(tiny, monkeypatch, capfd):
    """#137 : started est réarmé ; un feed après inactivité relance le preview."""
    import threading
    errors = []
    threading.excepthook = lambda args: errors.append(
        f"{args.exc_type.__name__}: {args.exc_value}"
    )
    monkeypatch.setenv("PREVIEW_TEST", "ok")
    capfd.readouterr()
    collected = []

    def drain():
        raw = capfd.readouterr().err
        collected.extend(
            json.loads(line)
            for line in raw.splitlines()
            if line.strip().startswith("{")
        )

    preview = live.Preview(start=time.time())
    preview.feed(SPEECH)
    assert wait_for(lambda: preview.started)
    # Laisse la file vider : queue.Empty après 2 s arrête le thread.
    assert wait_for(lambda: not preview.started, timeout=15.0)
    drain()
    assert any(
        e["event"] == "PREVIEW.STOPPED" and e.get("reason") == "queue_empty"
        for e in collected
    )
    # Reprise : le feed suivant redémarre un thread (started réarmé).
    preview.feed(SPEECH)
    assert wait_for(lambda: preview.started)
    preview.close()
    assert wait_for(lambda: not preview.started)
    time.sleep(0.5)
    drain()
    assert not errors, errors
    assert [e["event"] for e in collected].count("PREVIEW.STARTED") >= 2


def test_preview_invalid_json_error_code(tiny, monkeypatch, capfd):
    monkeypatch.setenv("PREVIEW_TEST", "badjson")
    capfd.readouterr()
    preview = live.Preview(start=time.time())
    preview.feed(SPEECH)
    assert wait_for(lambda: not preview.started)
    events = read_events(capfd)
    errors = [e for e in events if e["event"] == "PREVIEW.ERROR"]
    assert errors and errors[0]["error_code"] == "TINY.INVALID_JSON"
    raw = json.dumps(events)
    assert "pas du json" not in raw


def test_preview_timeout_is_structured(tiny, monkeypatch, capfd):
    monkeypatch.setenv("PREVIEW_TEST", "slow")
    monkeypatch.setattr(live, "PREVIEW_TIMEOUT", 0.5)
    capfd.readouterr()
    preview = live.Preview(start=time.time())
    preview.feed(SPEECH)
    assert wait_for(lambda: not preview.started, timeout=15.0)
    events = read_events(capfd)
    timeouts = [e for e in events if e["event"] == "PREVIEW.TIMEOUT"]
    assert timeouts and timeouts[0]["error_code"] == "PREVIEW.TIMEOUT"
    preview.close()


def test_deadline_is_per_exchange(tiny, monkeypatch, capfd):
    monkeypatch.setattr(live, "PREVIEW_TIMEOUT", 0.6)
    monkeypatch.setenv("PREVIEW_TEST", "ok")
    preview = live.Preview(start=time.time())
    try:
        for i in range(8):
            preview.feed(SPEECH)
            assert wait_for(lambda i=i: len(preview.previous.split()) == i + 1)
            time.sleep(0.1)
    finally:
        preview.close()
    assert wait_for(lambda: not preview.started)
    assert not any(e["event"] == "PREVIEW.TIMEOUT" for e in read_events(capfd))


def test_hung_write_and_stop(tiny, monkeypatch, capfd):
    monkeypatch.setattr(live, "PREVIEW_TIMEOUT", 0.5)
    monkeypatch.setenv("PREVIEW_TEST", "slow")
    preview = live.Preview(start=time.time())
    preview.feed(SPEECH * 2000)
    assert wait_for(lambda: preview.restarted)
    preview.close()
    assert wait_for(lambda: not preview.started)
    events = read_events(capfd)
    assert sum(e["event"] == "PREVIEW.TIMEOUT" for e in events) == 1
    assert not any(e["event"] == "PREVIEW.ERROR" for e in events)


def test_replay_does_not_duplicate_prefix(tiny, monkeypatch, capfd):
    cli = tiny / "tiny"
    cli.write_text("""#!/usr/bin/env python3
from pathlib import Path
import sys, time
marker = Path(__file__).with_suffix('.marker')
for index in range(2):
    sys.stdin.buffer.read(1280)
    if index == 1 and not marker.exists():
        marker.touch()
        time.sleep(20)
    print('[{"type":"commit","words":[{"text":"mot"}]}]', flush=True)
""")
    digest = hashlib.sha256(cli.read_bytes()).hexdigest()
    (tiny / "tiny.sha256").write_text(f"{digest}  tiny\n")
    monkeypatch.setattr(live, "PREVIEW_TIMEOUT", 0.75)
    preview = live.Preview(start=time.time())
    try:
        preview.feed(SPEECH)
        preview.feed(SPEECH)
        assert wait_for(lambda: preview.previous == "mot mot")
        assert preview.restarted
        with store.db() as d:
            row = d.execute("select body,rev from sessions").fetchone()
            assert tuple(row) == ("mot mot", 2)
    finally:
        preview.close()
    assert wait_for(lambda: not preview.started)
    events = read_events(capfd)
    assert sum(e["event"] == "PREVIEW.TIMEOUT" for e in events) == 1
    assert not any(e["event"] == "PREVIEW.ERROR" for e in events)
