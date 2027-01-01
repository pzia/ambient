"""Contrat #76 : TinyASR ne valide pas une finale vide sur parole (#48).

Faux exécutable Tiny et PCM synthétique, sans réseau. Distingue :
- parole + finale vide -> EmptyTranscript, partiels préservés, reprise bornée
- silence + finale vide -> valide (completed avec texte vide)
- parole + commit -> completed normal
"""

import hashlib
import json

import pytest

from ambient import api, audio, core, jobs, store
from ambient.config import Settings


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)  # RMS 1000 >= 180 : voiced
SILENCE = pcm_frame(0)  # RMS 0 : non voiced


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
    cli.write_text(
        """#!/usr/bin/env python3
import json, os, sys
case = os.environ.get('TINY_TEST', 'ok')
sys.stdin.buffer.read()
if case == 'ok':
    print(json.dumps([{'type': 'commit', 'words': [
        {'text': 'bonjour', 'start': 0.0, 'end': 0.5}]}]))
elif case == 'partial':
    print(json.dumps([{'type': 'partial',
        'open': [{'text': 'bon', 'start': 0.0, 'end': 0.2}], 'tail': []}]))
# 'empty' : ne produit aucune sortie
"""
    )
    cli.chmod(0o700)
    digest = hashlib.sha256(cli.read_bytes()).hexdigest()
    (models / "tiny.sha256").write_text(f"{digest}  tiny\n")
    monkeypatch.setattr(jobs, "should_yield", lambda j: False)
    api.configure(Settings(profiles=["tiny"], idle_seconds=0))
    return models


def test_tiny_speech_with_commit_completes(tiny, monkeypatch):
    monkeypatch.setenv("TINY_TEST", "ok")
    sid = audio.save(SPEECH * 25, "mic", 1)
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert job["result"] == "bonjour"
        assert job["tries"] == 0
        assert core.session(d, sid)["body"] == "bonjour"


def test_tiny_empty_final_on_speech_is_not_validated(tiny, monkeypatch):
    """Parole + aucune finale -> pas de completed, partiels préservés,
    reprise bornée (failed après 2 tries), aucune version propagée."""
    monkeypatch.setenv("TINY_TEST", "partial")
    sid = audio.save(SPEECH * 25, "mic", 1)
    for count, state in enumerate(["pending", "pending", "failed"], 1):
        assert jobs.step() and not jobs.step()
        with store.db(True) as d:
            job = d.execute("select * from jobs").fetchone()
            assert job["state"] == state
            assert job["tries"] == count
            assert job["result"] is None
            # Les partiels sont préservés pour diagnostic (#76).
            events = json.loads(job["events"])
            assert events[0]["type"] == "partial"
            done = d.execute(
                "select done from assets where id=?", (job["asset"],)
            ).fetchone()[0]
            assert done is None
            assert core.session(d, sid)["body"] == ""
            d.execute("update jobs set due=0")


def test_tiny_empty_final_on_silence_is_valid(tiny, monkeypatch):
    """Silence réel + aucune sortie -> finale vide valide, completed."""
    monkeypatch.setenv("TINY_TEST", "empty")
    sid = audio.save(SILENCE * 25, "mic", 1)
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert job["result"] == ""
        assert job["tries"] == 0
        assert core.session(d, sid)["body"] == ""


def test_empty_transcript_carries_events():
    events = [{"type": "partial", "open": []}]
    err = jobs.EmptyTranscript(events)
    assert str(err) == "TINY.EMPTY_TRANSCRIPT"
    assert err.events is events


def test_has_speech_detects_voiced_frames():
    assert jobs._has_speech(SPEECH * 10)
    assert not jobs._has_speech(SILENCE * 10)
    assert not jobs._has_speech(b"")


def test_incomplete_retries_noisy_greedy_and_keeps_provenance(tiny, monkeypatch):
    cli = tiny / "tiny"
    cli.write_text("""#!/usr/bin/env python3
import json, os, sys
pcm = sys.stdin.buffer.read()
words = [{"text": "debut", "start": 0.0, "end": 0.5}]
if os.environ["AMBIENT_TINY_BEAM"] == "1" and pcm[:1280] != b"\\xe8\\x03" * 640:
    words.append({"text": "suite", "start": 0.5, "end": 4.0})
print(json.dumps([{"type": "commit", "words": words}]))
""")
    digest = hashlib.sha256(cli.read_bytes()).hexdigest()
    (tiny / "tiny.sha256").write_text(f"{digest}  tiny\n")
    sid = audio.save((SPEECH + pcm_frame(500)) * 50, "mic", 1)
    assert jobs.step()
    with store.db(True) as d:
        assert core.session(d, sid)["body"] == ""
        assert d.execute("select state from jobs").fetchone()[0] == "pending"
        d.execute("update jobs set due=0")
    assert jobs.step()
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["result"] == "debut suite"
        assert core.session(d, sid)["body"] == "debut suite"
        old = json.loads(job["events"])[-1]
        assert old["type"] == "tiny_attempt"
        assert old["events"][-1]["noise"] is False
        assert old["events"][-1]["code"] == "TINY.INCOMPLETE_TRANSCRIPT"


def test_unresolved_truncation_remains_visible(tiny, monkeypatch):
    monkeypatch.setenv("TINY_TEST", "ok")
    sid = audio.save((SPEECH + pcm_frame(500)) * 50, "mic", 1)
    for _ in range(3):
        assert jobs.step()
        with store.db(True) as d:
            d.execute("update jobs set due=0")
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "failed"
        assert job["result"] is None
        assert core.session(d, sid)["body"] == ""
        events = json.loads(job["events"])
        assert events[-1]["prefix_samples"] == 5120
        assert events[-1]["code"] == "TINY.INCOMPLETE_TRANSCRIPT"
        assert sum(e["type"] == "tiny_attempt" for e in events) == 2


def test_last_retry_resets_on_pause_and_keeps_wav_times(tiny):
    cli = tiny / "tiny"
    cli.write_text("""#!/usr/bin/env python3
import json, sys
pcm = sys.stdin.buffer.read()
words = []
if len(pcm) == 208640:
    words = [{"text": "a" if pcm[10240] else "b", "start": 0.32, "end": 6.52}]
print(json.dumps([{"type": "commit", "words": words}]))
""")
    digest = hashlib.sha256(cli.read_bytes()).hexdigest()
    (tiny / "tiny.sha256").write_text(f"{digest}  tiny\n")
    phrase = (SPEECH + pcm_frame(500)) * 75
    sid = audio.save(phrase + SILENCE * 10 + phrase, "mic", 1)
    for _ in range(3):
        assert jobs.step()
        with store.db(True) as d:
            d.execute("update jobs set due=0")
    with store.db() as d:
        job = d.execute("select * from jobs").fetchone()
        assert job["state"] == "completed"
        assert core.session(d, sid)["body"] == "a b"
        events = json.loads(job["events"])
        assert [e["words"][0]["start"] for e in events if e["type"] == "commit"] == [0, 6.2]
        assert sum(e["type"] == "tiny_attempt" for e in events) == 2
