"""Tests des métriques de capture exposées par doctor (#96, phase 4)."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ambient import audio, spool, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


class FakeStdout:
    def __init__(self, data: bytes):
        self.data = data

    def read(self, n: int) -> bytes:
        chunk, self.data = self.data[:n], self.data[n:]
        return chunk


class FakePopen:
    def __init__(self, data: bytes):
        self.stdout = FakeStdout(data)

    def kill(self):
        pass

    def poll(self):
        return 0


def make_track(monkeypatch, data: bytes, ticks: list[float]) -> audio.Track:
    it = iter(ticks)
    monkeypatch.setattr(audio, "elapsed", lambda: next(it, ticks[-1]))
    monkeypatch.setattr(audio.sp, "Popen", lambda *a, **k: FakePopen(data))
    monkeypatch.setattr(audio, "Preview", MagicMock())
    return audio.Track("fake", audio.CaptureClock())


def test_pending_oldest_age():
    assert spool.pending_oldest_age() is None
    audio.save(b"a" * 32000, "fake", 100.0, aid="a" * 32)
    # Simule un clip encore en attente.
    folder = store.root() / "hot" / ("pending-" + "b" * 32)
    folder.mkdir()
    age = spool.pending_oldest_age()
    assert age is not None and 0 <= age < 10


def test_publish_capture_stats_states():
    t = SimpleNamespace(frames_read=100, frames_lost=0, write_errors=0, restarts=0)
    audio.publish_capture_stats({"mic": t}, {}, False, set())
    with store.db() as d:
        stats = json.loads(
            d.execute("select value from runtime where key='capture:stats'")
            .fetchone()[0]
        )
    assert stats["state"] == "stopped"
    audio.publish_capture_stats({"mic": t}, {}, True, set())
    with store.db() as d:
        stats = json.loads(
            d.execute("select value from runtime where key='capture:stats'")
            .fetchone()[0]
        )
    assert stats["state"] == "no_source"
    audio.publish_capture_stats({"mic": t}, {}, True, {"mic"})
    with store.db() as d:
        stats = json.loads(
            d.execute("select value from runtime where key='capture:stats'")
            .fetchone()[0]
        )
    assert stats["state"] == "ok"
    assert stats["frames_read"] == 100
    # Dégradé : trames perdues + agrégation avec une piste retirée.
    t.frames_lost = 3
    retired = {
        "old": {"frames_read": 50, "frames_lost": 2, "write_errors": 1, "restarts": 1}
    }
    audio.publish_capture_stats({"mic": t}, retired, True, {"mic"})
    with store.db() as d:
        stats = json.loads(
            d.execute("select value from runtime where key='capture:stats'")
            .fetchone()[0]
        )
    assert stats["state"] == "degraded"
    assert stats["frames_read"] == 150
    assert stats["frames_lost"] == 5
    assert stats["write_errors"] == 1
    assert stats["track_restarts"] == 1


def test_track_counts_frames_read_and_lost(monkeypatch):
    frame = b"\x00\x00" * 320  # silence : pas d'emit, pas de save
    data = frame * 5
    # Ticks : 2 frames normales, un trou de 0.26 s (~12 trames perdues), 2 frames.
    ticks = [1000.0, 1000.0, 1000.0, 1000.02, 1000.04, 1000.30, 1000.32]
    track = make_track(monkeypatch, data, ticks)
    track.thread.join(3)
    assert track.frames_read == 5
    assert track.frames_lost == 12
    assert track.write_errors == 0


def test_track_counts_write_errors(monkeypatch):
    loud = b"\x00\x40" * 320 * 20  # parole bruyante continue
    ticks = [1000.0 + 0.02 * i for i in range(30)]
    track = make_track(monkeypatch, loud, ticks)

    def fail_save(*a, **k):
        raise OSError("STORAGE.FULL")

    monkeypatch.setattr(audio, "save", fail_save)
    track.thread.join(3)
    assert track.write_errors >= 1


def test_doctor_exposes_capture_metrics():
    from ambient.diagnostics import doctor

    report = doctor()
    assert report["capture"] is None  # jamais publié
    assert report["capture_assessment"] == "capture_stopped"  # record=False
    assert "pending_oldest_age_s" in report
    # Publie des stats dégradées puis vérifie l'assessment.
    t = SimpleNamespace(frames_read=10, frames_lost=2, write_errors=0, restarts=0)
    audio.publish_capture_stats({"mic": t}, {}, True, {"mic"})
    with store.db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.record',json('true')) where id=1"
        )
    report = doctor()
    assert report["capture"]["state"] == "degraded"
    assert report["capture_assessment"] == "capture_degraded"
    assert report["capture"]["frames_lost"] == 2


def test_doctor_assessment_stt_failure():
    from ambient.diagnostics import doctor

    t = SimpleNamespace(frames_read=10, frames_lost=0, write_errors=0, restarts=0)
    audio.publish_capture_stats({"mic": t}, {}, True, {"mic"})
    # #153 : la boucle publie toujours 'pcm' avec les statistiques ; sans trames
    # récentes prouvées, doctor ne doit pas annoncer une capture saine.
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('pcm',?)",
            (json.dumps([audio.elapsed() - 1.0]),),
        )
        d.execute(
            "update config set value=json_set(value,'$.record',json('true')) where id=1"
        )
        d.execute("insert or ignore into sessions(id) values(1)")
        d.execute("insert into assets(id,sid) values('a',1)")
        d.execute(
            "insert into jobs(asset,profile,state,tries) values('a','tiny','failed',2)"
        )
    report = doctor()
    assert report["capture_assessment"] == "stt_failure"
