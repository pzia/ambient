"""Tests de la fraîcheur du diagnostic de capture (#153).

La boucle de capture publie ses statistiques environ chaque seconde ; doctor ne
doit jamais annoncer une capture saine sur des statistiques périmées ou sans
trames qui circulent.
"""

import json
import time

import pytest

from ambient import audio, store, update
from ambient.diagnostics import CAPTURE_STALE_S, doctor


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def publish_stats(state="ok", frames_read=100, age_s=0.0):
    stats = {
        "state": state,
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


def publish_pcm(age_s=0.0):
    """Horodatages de dernière trame dans le domaine CLOCK_BOOTTIME."""
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('pcm',?)",
            (json.dumps([audio.elapsed() - age_s]),),
        )


def assessment():
    return doctor()["capture_assessment"]


def test_record_off_is_voluntary_stop():
    update.set_record(False)
    publish_stats(state="ok", age_s=0.0)
    publish_pcm(age_s=0.0)
    assert assessment() == "capture_stopped"


def test_no_stats_is_unknown():
    update.set_record(True)
    assert assessment() == "unknown"


def test_stale_ok_stats_are_not_healthy():
    """Reproduction #153 : stats « ok » vieilles d'une heure, zéro flux actif."""
    update.set_record(True)
    publish_stats(state="ok", age_s=3600.0)
    publish_pcm(age_s=3600.0)
    assert assessment() == "capture_stale"


def test_stale_threshold_boundary():
    update.set_record(True)
    publish_stats(state="ok", age_s=CAPTURE_STALE_S + 1)
    publish_pcm(age_s=0.0)
    assert assessment() == "capture_stale"
    publish_stats(state="ok", age_s=CAPTURE_STALE_S - 1)
    publish_pcm(age_s=0.0)
    assert assessment() == "capture_ok"


def test_fresh_frames_flowing_is_healthy_even_in_silence():
    """Silence avec trames qui circulent : capture saine."""
    update.set_record(True)
    publish_stats(state="ok", frames_read=100, age_s=0.0)
    publish_pcm(age_s=1.0)
    assert assessment() == "capture_ok"


def test_fresh_stats_without_recent_frames_is_blocked():
    update.set_record(True)
    publish_stats(state="ok", frames_read=100, age_s=0.0)
    publish_pcm(age_s=60.0)  # dernière trame il y a une minute
    assert assessment() == "capture_blocked"


def test_no_frame_read_yet_is_starting():
    update.set_record(True)
    publish_stats(state="ok", frames_read=0, age_s=0.0)
    publish_pcm(age_s=0.0)
    assert assessment() == "capture_starting"


def test_published_stopped_while_record_on_is_starting():
    update.set_record(True)
    publish_stats(state="stopped", frames_read=50, age_s=0.0)
    publish_pcm(age_s=0.0)
    assert assessment() == "capture_starting"


def test_degraded_and_no_source_are_preserved():
    update.set_record(True)
    publish_stats(state="degraded", age_s=0.0)
    publish_pcm(age_s=0.0)
    assert assessment() == "capture_degraded"
    publish_stats(state="no_source", age_s=0.0)
    assert assessment() == "no_source"


def test_stt_failure_only_when_capture_healthy():
    update.set_record(True)
    with store.db(True) as d:
        from ambient import core

        sid = core.create(d)
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            ("a" * 32, sid, "fake", 0.0, 1000, "x"),
        )
        d.execute(
            "insert into jobs(asset,profile,state) values(?,?,?)",
            ("a" * 32, "tiny", "failed"),
        )
    publish_stats(state="ok", frames_read=100, age_s=0.0)
    publish_pcm(age_s=1.0)
    assert assessment() == "stt_failure"
    # Un blocage de capture prime sur l'échec STT.
    publish_pcm(age_s=60.0)
    assert assessment() == "capture_blocked"


def test_process_stop_then_resume():
    """Arrêt du processus puis reprise : périmé puis sain à nouveau."""
    update.set_record(True)
    publish_stats(state="ok", frames_read=100, age_s=0.0)
    publish_pcm(age_s=1.0)
    assert assessment() == "capture_ok"
    # Processus arrêté : plus aucune publication, les stats vieillissent.
    publish_stats(state="ok", frames_read=100, age_s=CAPTURE_STALE_S + 5)
    publish_pcm(age_s=CAPTURE_STALE_S + 5)
    assert assessment() == "capture_stale"
    # Reprise : la boucle publie à nouveau des statistiques fraîches.
    publish_stats(state="ok", frames_read=200, age_s=0.0)
    publish_pcm(age_s=1.0)
    assert assessment() == "capture_ok"
