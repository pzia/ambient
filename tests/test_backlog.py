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
