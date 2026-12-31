import hashlib
import subprocess
import sys
import wave

import pytest

from ambient import audio, core, jobs, spool, store
from ambient.diagnostics import doctor
from ambient.timeline import get_reference

# Kill a separate writer inside or just outside the real transaction. No Python
# cleanup, including SQLite context managers, runs at the simulated crash.
WRITER = """
import os,sys
from contextlib import contextmanager
from ambient import audio, store, spool
from ambient.timeline import AudioReference
@contextmanager
def interrupt(write=False):
    with store.db(write) as d:
        yield d
        if write and sys.argv[1]=='before': os._exit(71)
    if write: os._exit(72)
spool.db=interrupt
reference=AudioReference(source='synthetic',clock_domain='capture-test:0',time_base='unix',start_sample=1600000,end_sample=1616000,start_unix=100.0,pcm_samples=16000,segmentation_version=2,vad_version='energy-v1',frame_ms=20,forced_max_duration=True,leading_overlap_samples=320,trailing_overlap_samples=640,threshold_rms=123.0)
audio.save(b'\\x01\\x02'*16000,'synthetic',100.0,aid='a'*32,reference=reference)
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()


@pytest.mark.parametrize("stage", ["before", "after"])
def test_process_death(stage, monkeypatch):
    result = subprocess.run(
        [sys.executable, "-c", WRITER, stage], timeout=20, check=False
    )
    assert result.returncode == (71 if stage == "before" else 72)
    assert spool.pending_count() == 1
    with store.db(True) as d:
        assert d.execute("select count(*) from assets").fetchone()[0] == int(
            stage == "after"
        )
        d.execute("""update config set value='{"profiles":["nano"]}'""")
    store.init()
    assert spool.recover() == 0
    assert spool.recover() == 0
    with store.db(True) as d:
        assert d.execute("select count(*) from sessions").fetchone()[0] == 1
        (a,) = store.rows(d, "select * from assets")
        assert (a["source"], a["start"], a["ms"]) == ("synthetic", 100, 1000)
        assert a["id"] == "a" * 32
        reference = get_reference(d, a["id"])
        assert reference.clock_domain == "capture-test:0"
        assert reference.start_sample == 1600000
        assert reference.end_sample == 1616000
        assert reference.start_unix == 100.0
        assert reference.forced_max_duration is True
        assert reference.leading_overlap_samples == 320
        assert reference.trailing_overlap_samples == 640
        assert reference.threshold_rms == 123.0
        assert reference.segmentation_version == 2
        assert reference.vad_version == "energy-v1"
        path = store.root() / "hot" / a["id"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == a["sha"]
        with wave.open(str(path)) as f:
            assert f.readframes(16000) == b"\x01\x02" * 16000
        assert store.rows(d, "select asset,profile,state from jobs") == [
            dict(asset=a["id"], profile="tiny", state="pending")
        ]
        d.execute("update config set value='{}'")
    monkeypatch.setattr(jobs, "available", lambda *args: True)
    monkeypatch.setattr(jobs, "infer", lambda *args: ("essai", []))
    assert jobs.step()
    assert not jobs.step()
    with store.db() as d:
        assert core.session(d, a["sid"])["body"] == "essai"
        assert d.execute("select count(*) from ops").fetchone()[0] == 1


def test_corruption_does_not_block_valid_import(monkeypatch):
    with store.db(True) as d:
        sid = core.create(d, "Import")
    with monkeypatch.context() as patch:
        patch.setattr(spool, "register", lambda *_: (_ for _ in ()).throw(OSError()))
        for n in ("b", "c"):
            with pytest.raises(OSError):
                audio.save(b"\x00\x01" * 100, "import", 0, sid, n * 32)
    broken = store.root() / "hot" / ("pending-" + "b" * 32) / "audio.wav"
    broken.write_bytes(b"truncated")
    assert spool.recover() == 1
    assert broken.exists()
    assert doctor()["pending_clips"] == 1
    with store.db() as d:
        assert store.rows(d, "select id,sid from assets") == [
            dict(id="c" * 32, sid=sid)
        ]


def test_replay_preserves_partial_and_human_correction(monkeypatch):
    aid = "d" * 32
    with store.db(True) as d:
        sid = core.create(d, active=50)
        core.reconcile(d, sid, aid, "partial", "Une faute")
        core.change(
            d,
            sid,
            core.Edit(oid="fix", base=1, pos=0, before="Une faute", insert="! corrigé"),
        )
    with monkeypatch.context() as patch:
        patch.setattr(spool, "publish", lambda *_: (_ for _ in ()).throw(OSError()))
        with pytest.raises(OSError):
            audio.save(b"\x00\x01" * 100, "mic", 50, aid=aid)
    with store.db(True) as d:
        d.execute("update sessions set active=null")
        core.create(d, active=1000)
    assert spool.recover() == 0
    with store.db(True) as d:
        assert d.execute("select sid from assets").fetchone()[0] == sid
        core.reconcile(d, sid, aid, "tiny", "Une faute.")
        assert core.session(d, sid)["body"] == "! corrigé"


def test_recover_missing_link_and_delayed_session():
    subprocess.run([sys.executable, "-c", WRITER, "after"], check=False, timeout=20)
    link = store.root() / "hot" / ("a" * 32)
    link.unlink()
    assert spool.recover() == 0
    assert link.is_file()
    with store.db(True) as d:
        new = core.create(d, active=2000)
    previous = audio.save(b"\x00\x01" * 100, "monitor", 101)
    assert previous != new
    with store.db() as d:
        assert d.execute("select count(*) from sessions").fetchone()[0] == 2
