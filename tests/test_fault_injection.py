"""Fault injection (SQLite, subprocess, disque, pending) et support bundle
expurgé (#96, phase 5).

Chaque test injecte une panne à un point stratégique puis vérifie qu'elle est
détectée, journalisée (expurgée) et récupérable sans doublon ni perte.
"""

import json
import sqlite3
import zipfile
from unittest.mock import MagicMock

import pytest

from ambient import audio, core, jobs, metro, spool, store, workers


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    # #265 : ces tests ciblent le chemin journald (#135) ; le store
    # applicatif, désormais source primaire, est coupé pour l'exercer.
    monkeypatch.setattr(metro, "record_event", lambda *a, **k: None)


def log_records(capsys):
    return [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.strip().startswith("{")
    ]


def test_sqlite_failure_job_retry_no_duplicate(monkeypatch, capsys):
    """SQLite en panne pendant l'inférence : retry journalisé, pas de doublon."""
    monkeypatch.setattr(jobs, "available", lambda *a: True)
    monkeypatch.setattr(jobs, "admission", lambda _: "OK")
    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)
    calls = {"n": 0}

    def flaky_infer(j, _):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked (injected)")
        return "texte rétabli", []

    monkeypatch.setattr(jobs, "infer", flaky_infer)
    assert jobs.step()  # 1er passage : panne injectée
    with store.db() as d:
        rows = d.execute("select state,tries from jobs").fetchall()
        assert len(rows) == 1  # aucun doublon de job
        assert rows[0]["state"] == "pending" and rows[0]["tries"] == 1
    events = [r for r in log_records(capsys) if r["event"] == "JOB.RETRY"]
    assert len(events) == 1
    assert events[0]["error_code"] == "JOB.INFER_ERROR"
    assert "database is locked" not in json.dumps(events)  # message expurgé
    # Rétablissement : le job est traité sans doublon.
    with store.db(True) as d:
        d.execute("update jobs set due=0")
    assert jobs.step()
    with store.db() as d:
        rows = d.execute("select state,result from jobs").fetchall()
        assert len(rows) == 1 and rows[0]["state"] == "completed"
        assert rows[0]["result"] == "texte rétabli"


def test_subprocess_failure_track_logged_expurged(monkeypatch, capsys):
    """ffmpeg en échec en cours de lecture : CAPTURE.TRACK_ERROR expurgé."""
    frame = b"\x00\x00" * 320

    class BrokenStdout:
        def __init__(self):
            self.calls = 0

        def read(self, n):
            self.calls += 1
            if self.calls == 1:
                return frame
            raise OSError("/home/prive/secret ffmpeg failed")

    class BrokenPopen:
        def __init__(self, *a, **k):
            self.stdout = BrokenStdout()

        def kill(self):
            pass

    it = iter([1000.0 + 0.02 * i for i in range(10)])
    monkeypatch.setattr(audio, "elapsed", lambda: next(it, 1000.2))
    monkeypatch.setattr(audio.sp, "Popen", BrokenPopen)
    monkeypatch.setattr(audio, "Preview", lambda *a, **k: None)
    track = audio.Track("mic", audio.CaptureClock())
    track.thread.join(3)
    events = [r for r in log_records(capsys) if r["event"] == "CAPTURE.TRACK_ERROR"]
    assert len(events) == 1
    assert events[0]["error_code"] == "CAPTURE.TRACK_ERROR"
    assert events[0]["kind"] == "OSError"
    # Le message d'exception (chemin privé) n'est jamais journalisé.
    assert "/home/prive" not in capsys.readouterr().err


def test_disk_full_write_error_logged_and_recoverable(monkeypatch, capsys):
    """Disque plein pendant save() : erreur comptée, journalisée, récupérable."""
    loud = b"\x00\x40" * 320 * 20
    it = iter([1000.0 + 0.02 * i for i in range(30)])
    monkeypatch.setattr(audio, "elapsed", lambda: next(it, 1000.6))

    class FakeStdout:
        def __init__(self, data):
            self.data = data

        def read(self, n):
            chunk, self.data = self.data[:n], self.data[n:]
            return chunk

    class FakePopen:
        def __init__(self, *a, **k):
            self.stdout = FakeStdout(loud)

        def kill(self):
            pass

    monkeypatch.setattr(audio.sp, "Popen", FakePopen)
    monkeypatch.setattr(audio, "Preview", MagicMock())
    track = audio.Track("mic", audio.CaptureClock())
    full = {"value": True}
    real_save = audio.save

    def flaky_save(*a, **k):
        if full["value"]:
            raise OSError("STORAGE.FULL")
        return real_save(*a, **k)

    monkeypatch.setattr(audio, "save", flaky_save)
    track.thread.join(3)
    assert track.write_errors >= 1
    events = [r for r in log_records(capsys) if r["event"] == "CAPTURE.TRACK_ERROR"]
    assert events and "STORAGE.FULL" not in json.dumps(events)
    # Disque rétabli : les écritures redeviennent possibles.
    full["value"] = False
    monkeypatch.setattr(audio, "save", real_save)
    monkeypatch.setattr(audio, "room", lambda: True)
    audio.save(b"b" * 32000, "fake", 200.0, aid="b" * 32)
    with store.db() as d:
        assert d.execute("select count(*) from assets").fetchone()[0] == 1


def test_pending_corruption_skipped_and_valid_recovered(monkeypatch, capsys):
    """Manifest pending corrompu : ignoré et journalisé, les valides passent."""
    hot = store.root() / "hot"
    bad = hot / ("pending-" + "b" * 32)
    bad.mkdir()
    (bad / "clip.json").write_text("{corrompu")  # JSON invalide injecté
    (bad / "audio.wav").write_bytes(b"wav")
    good_aid = "a" * 32
    audio.save(b"a" * 32000, "fake", 100.0, aid=good_aid)
    # Remet un clip valide en attente pour la récupération.
    good = hot / ("pending-" + "c" * 32)
    good.mkdir()
    clip = spool.Clip(
        aid="c" * 32,
        sid=None,
        source="fake",
        start=300.0,
        ms=2000,
        sha="0" * 64,
        profiles=["tiny"],
    )
    import hashlib
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(b"c" * 32000)
    data = buf.getvalue()
    clip = clip.model_copy(update={"sha": hashlib.sha256(data).hexdigest()})
    (good / "clip.json").write_text(clip.model_dump_json())
    (good / "audio.wav").write_bytes(data)
    assert spool.recover() >= 1
    events = [r for r in log_records(capsys) if r["event"] == "SPOOL.RECOVER_SKIP"]
    assert events
    assert events[0]["error_code"] == "SPOOL.RECOVER_ERROR"
    assert events[0]["ids"]["asset"] == "b" * 32
    # Le clip corrompu reste en place (pas de perte), le valide est publié.
    assert bad.exists()
    with store.db() as d:
        assert d.execute("select 1 from assets where id=?", ("c" * 32,)).fetchone()


def test_support_bundle_expurged(tmp_path, monkeypatch):
    """Le support bundle ne fuit ni transcript, ni secret, ni chemin privé."""
    from ambient import diagnostics
    from ambient.diagnostics import support_bundle

    # Collecte journald déterministe : journal absent dans le bac à sable.
    monkeypatch.setattr(
        diagnostics, "_journalctl", lambda args: (_ for _ in ()).throw(FileNotFoundError())
    )
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(
                oid="1", base=0, pos=0, before="", insert="TRANSCRIPT PRIVÉ SECRET"
            ),
        )
    workers.record_retry("jobs", 2, 4.0, "WORKER.EXIT")
    bundle = tmp_path / "support.zip"
    support_bundle(bundle)
    with zipfile.ZipFile(bundle) as z:
        assert set(z.namelist()) == {
            "doctor.json",
            "workers.json",
            "logs.json",
            "README.txt",
        }
        content = b"".join(z.read(n) for n in z.namelist()).decode()
        workers_data = json.loads(z.read("workers.json"))
        manifest = json.loads(z.read("logs.json"))
    assert "TRANSCRIPT PRIVÉ SECRET" not in content
    assert str(tmp_path) not in content  # aucun chemin privé
    assert any(w["worker"] == "jobs" for w in workers_data)
    assert all(
        i["status"] == "absent" for i in manifest["services"].values()
    )
