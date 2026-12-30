import sqlite3
import subprocess
from contextlib import contextmanager

import pytest

from ambient import __main__ as cli
from ambient import archive, audio, jobs, providers, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()


@pytest.mark.parametrize(
    "stage", ["before_commit", "after_commit", "before_unlink", "after_unlink"]
)
def test_duplicate_purge(stage, monkeypatch):
    for letter in "ab":
        audio.save(b"ab" * 16000, "fake", 100.0, aid=letter * 32)
    with store.db(True) as d:
        assert d.execute("select count(*) from jobs").fetchone()[0] == 1
        assert d.execute("select done from assets where id=?", ("b" * 32,)).fetchone()[
            0
        ]
        d.execute("update assets set done=1 where done is not null")
    path = store.root() / "hot" / ("b" * 32)

    @contextmanager
    def crash(write=False):
        with store.db(write) as d:
            yield d
            pending = d.execute(
                "select 1 from runtime where key like 'purge:%'"
            ).fetchone()
            if pending and stage == "before_commit":
                raise InterruptedError
        if pending and stage == "after_commit":
            raise InterruptedError

    unlink = type(path).unlink

    def cut(p, *args, **kwargs):
        if p == path and stage == "before_unlink":
            raise InterruptedError
        unlink(p, *args, **kwargs)
        if p == path and stage == "after_unlink":
            raise InterruptedError

    with monkeypatch.context() as m:
        m.setattr(archive, "db", crash)
        m.setattr(type(path), "unlink", cut)
        archive.maintain()
    with store.db() as d:
        assert (
            path.exists()
            or d.execute(
                "select volume from assets where id=?", (path.name,)
            ).fetchone()[0]
            == "purged"
        )
    archive.maintain()
    assert not path.exists()
    with store.db() as d:
        assert not d.execute(
            "select 1 from runtime where key like 'purge:%'"
        ).fetchone()


@pytest.mark.parametrize("mod", [jobs, providers, archive])
@pytest.mark.parametrize(
    "err", [sqlite3.OperationalError, OSError, subprocess.SubprocessError]
)
def test_supervision(mod, err, monkeypatch, capsys):
    def fail():
        raise err("PRIVATE")

    monkeypatch.setattr(mod, "maintain" if mod == archive else "step", fail)
    delays = []
    monkeypatch.setattr(cli.time, "sleep", delays.append)
    monkeypatch.setattr(cli.os, "_exit", lambda _: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        cli.supervise(mod.run)
    assert delays == [1, 2, 4, 8, 16]
    assert "PRIVATE" not in str(capsys.readouterr())


def test_deadline(monkeypatch):
    import sys

    from ambient import live

    real = subprocess.Popen
    processes = []

    def hang(cmd, **kwargs):
        p = real([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
        processes.append(p)
        return p

    monkeypatch.setattr(live.subprocess, "Popen", hang)
    monkeypatch.setattr(live, "available", lambda *_: True)
    monkeypatch.setattr(live, "PREVIEW_TIMEOUT", 0.2)
    for size in (640, 1000000):
        preview = live.Preview(1.0)
        preview.feed(bytes(size))
        assert live.slot.acquire(timeout=4)
        live.slot.release()
        assert processes[-1].poll() is not None


def test_clock(monkeypatch):
    from ambient.live import conversation

    monkeypatch.setattr(audio, "elapsed", lambda: 10.0)
    monkeypatch.setattr(audio.time, "time", lambda: 5000.0)
    clock = audio.CaptureClock()
    with store.db(True) as d:
        sid = conversation(d, clock.timestamp(10))
        for wall in (1.0, 1000000.0):
            monkeypatch.setattr(audio.time, "time", lambda wall=wall: wall)
            assert conversation(d, clock.timestamp(15)) == sid
        assert conversation(d, clock.timestamp(310)) != sid


def test_order():
    from ambient import core

    with store.db(True) as d:
        sid = core.create(d)
        for t in (1, 2, 3):
            d.execute(
                "insert into assets(id,sid,start) values(?,?,?)", (str(t), sid, t)
            )
        core.reconcile(d, sid, "3", "tiny", "trois")
        core.change(
            d,
            sid,
            core.Edit(oid="manual", base=1, pos=0, before="trois", insert="! Trois 🐦"),
        )
        for key, text in [("1", "un"), ("2", "deux"), ("3", "écrasé")]:
            core.reconcile(d, sid, key, "tiny", text)
        assert core.session(d, sid)["body"] == "un\ndeux\n! Trois 🐦"


def test_binary_digest(monkeypatch):
    import hashlib

    m = store.root() / "models"
    for name in ("tiny", "fr-de.tzf", "silero_vad.onnx"):
        (m / name).write_bytes(b"fixture")
        monkeypatch.setitem(jobs.HASH, name, hashlib.sha256(b"fixture").hexdigest())
    (m / "tiny").chmod(0o700)
    assert not jobs.available("tiny", True)
    (m / "tiny.sha256").write_text(jobs.HASH["tiny"] + "  tiny\n")
    assert jobs.available("tiny", True)
    (m / "tiny").write_bytes(b"changed")
    assert not jobs.available("tiny", True)


@pytest.mark.parametrize("phase", ["stage", "stop", "switch", "started"])
def test_restart_update(phase, monkeypatch):
    from ambient import update

    old = store.root() / "releases/initial"
    old.mkdir(parents=True)
    update.switch(old)
    calls = []
    monkeypatch.setattr(update, "system", lambda *a: calls.append(a))
    stage = update.prepare()
    (stage / "partial").write_text("test")
    if phase != "stage":
        update.journal(old, stage, True)
        if phase != "stop":
            update.switch(stage)
        if phase == "started":
            update.system("start", "ambient-api")
    update.recover()
    update.recover()
    assert (store.root() / "current").resolve() == old and not stage.exists()
    assert not calls if phase == "stage" else calls[-1][0] == "is-active"


def test_r07_two_tracks_correction_during_append():
    from ambient import core

    with store.db(True) as d:
        sid = core.create(d)
        for t, source in enumerate(("micro", "monitor")):
            d.execute(
                "insert into assets(id,sid,start,source) values(?,?,?,?)",
                (source, sid, t, source),
            )
            core.reconcile(d, sid, source, "partial", "@Amelie: voix")
        core.change(
            d,
            sid,
            core.Edit(
                oid="split",
                base=1,
                pos=0,
                before="@Amelie: voix",
                insert="@Nathalie: **SUPERPRO**\n! note #suivi",
            ),
        )
        core.reconcile(d, sid, "micro", "tiny", "@Amelie: faux")
        core.reconcile(d, sid, "monitor", "tiny", "@Amelie: autre voix")
    store.init()
    archive.maintain()
    with store.db() as d:
        doc = core.transcript(d, sid)
        assert [s[2] for s in doc["speakers"]] == ["nathalie", "amelie"]
        assert doc["annotations"] == [[2, "! note #suivi"]]
        assert "faux" not in doc["body"] and "autre voix" in doc["body"]
        assert (store.root() / "archive" / f"session-{sid}.md").read_text() == doc[
            "body"
        ]
        left, right = doc["passages"]
        assert left["range"][1] == right["range"][0]
        assert (
            d.execute("select origin from ops where oid='split'").fetchone()[0]
            == "human"
        )
