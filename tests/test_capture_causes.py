"""Tests des causes distinctes de non-capture (#156).

Disque plein, source absente, échec d'énumération et arrêt volontaire ne
doivent plus produire le même diagnostic « no_source ».
"""

import json
import time
from types import SimpleNamespace

import pytest

from ambient import audio, store, update
from ambient.diagnostics import doctor


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def settings(record=True, sources=("mic",)):
    return SimpleNamespace(record=record, sources=list(sources))


def test_wanted_sources_voluntary_stop(monkeypatch):
    monkeypatch.setattr(audio, "room", lambda: True)
    assert audio.wanted_sources(settings(record=False)) == (set(), "stopped")


def test_wanted_sources_no_space(monkeypatch):
    monkeypatch.setattr(audio, "room", lambda: False)
    assert audio.wanted_sources(settings()) == (set(), "no_space")


def test_wanted_sources_enum_error(monkeypatch):
    monkeypatch.setattr(audio, "room", lambda: True)
    monkeypatch.setattr(
        audio, "sources_detailed", lambda: ([], "CAPTURE.PATCTL_ERROR")
    )
    assert audio.wanted_sources(settings()) == (set(), "enum_error")


def test_wanted_sources_absent(monkeypatch):
    monkeypatch.setattr(audio, "room", lambda: True)
    monkeypatch.setattr(audio, "sources_detailed", lambda: ([], None))
    assert audio.wanted_sources(settings()) == (set(), "no_source")
    monkeypatch.setattr(audio, "sources_detailed", lambda: (["mic"], None))
    assert audio.wanted_sources(settings(sources=("autre",))) == (set(), "no_source")


def test_wanted_sources_ok(monkeypatch):
    monkeypatch.setattr(audio, "room", lambda: True)
    monkeypatch.setattr(audio, "sources_detailed", lambda: (["mic", "webcam"], None))
    assert audio.wanted_sources(settings()) == ({"mic"}, None)


def test_sources_detailed_success(monkeypatch):
    monkeypatch.setattr(
        audio.sp,
        "check_output",
        lambda *a, **k: json.dumps(
            [{"name": "mic"}, {"name": "ambient.monitor"}]
        ).encode(),
    )
    assert audio.sources_detailed() == (["mic"], None)
    assert audio.sources() == ["mic"]


def test_sources_detailed_error_logged_and_distinct(monkeypatch, capsys):
    def boom(*a, **k):
        raise OSError("pactl absent /home/user/x")

    monkeypatch.setattr(audio.sp, "check_output", boom)
    assert audio.sources_detailed() == ([], "CAPTURE.PATCTL_ERROR")
    err = capsys.readouterr().err
    assert "CAPTURE.SOURCES_ERROR" in err
    assert "/home/user" not in err  # jamais de chemin privé dans les journaux


def track(frames_read=10, frames_lost=0, write_errors=0, restarts=0):
    return SimpleNamespace(
        frames_read=frames_read,
        frames_lost=frames_lost,
        write_errors=write_errors,
        restarts=restarts,
    )


def published_stats():
    with store.db() as d:
        row = d.execute(
            "select value from runtime where key='capture:stats'"
        ).fetchone()
    return json.loads(row[0])


def test_publish_stats_cause_from_counters():
    audio.publish_capture_stats({"mic": track(write_errors=2)}, {}, True, {"mic"})
    stats = published_stats()
    assert stats["state"] == "degraded"
    assert stats["cause"] == "write_error"
    audio.publish_capture_stats({"mic": track(frames_lost=1)}, {}, True, {"mic"})
    assert published_stats()["cause"] == "frame_loss"
    audio.publish_capture_stats({"mic": track(restarts=1)}, {}, True, {"mic"})
    assert published_stats()["cause"] == "restart"
    audio.publish_capture_stats({"mic": track()}, {}, True, {"mic"})
    stats = published_stats()
    assert stats["state"] == "ok"
    assert stats["cause"] is None


def test_publish_stats_explicit_cause_preserved():
    audio.publish_capture_stats({}, {}, True, set(), cause="no_space")
    stats = published_stats()
    assert stats["state"] == "no_source"
    assert stats["cause"] == "no_space"
    audio.publish_capture_stats({}, {}, False, set(), cause="stopped")
    stats = published_stats()
    assert stats["state"] == "stopped"
    assert stats["cause"] == "stopped"


def publish_stats(state="ok", cause=None, frames_read=100, age_s=0.0):
    stats = {
        "state": state,
        "cause": cause,
        "frames_read": frames_read,
        "frames_lost": 0,
        "track_restarts": 0,
        "write_errors": 0,
        "tracks": {},
        "updated": time.time() - age_s,
    }
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('capture:stats',?)",
            (json.dumps(stats),),
        )
        d.execute(
            "insert or replace into runtime values('pcm',?)",
            (json.dumps([audio.elapsed() - 1.0]),),
        )


def test_doctor_distinguishes_no_space():
    update.set_record(True)
    publish_stats(state="no_source", cause="no_space")
    assert doctor()["capture_assessment"] == "capture_no_space"


def test_doctor_distinguishes_enum_error():
    update.set_record(True)
    publish_stats(state="no_source", cause="enum_error")
    assert doctor()["capture_assessment"] == "capture_enum_error"


def test_doctor_keeps_plain_no_source():
    update.set_record(True)
    publish_stats(state="no_source", cause="no_source")
    assert doctor()["capture_assessment"] == "no_source"
    # Anciennes statistiques sans champ cause : repli sur l'état.
    publish_stats(state="no_source", cause=None)
    assert doctor()["capture_assessment"] == "no_source"


def test_doctor_recovery_after_no_space():
    """Chaque cause puis le rétablissement (#156)."""
    update.set_record(True)
    publish_stats(state="no_source", cause="no_space")
    assert doctor()["capture_assessment"] == "capture_no_space"
    publish_stats(state="ok", cause=None)
    assert doctor()["capture_assessment"] == "capture_ok"
