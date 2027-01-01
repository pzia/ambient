"""Tests de la fraîcheur et de la présence par source (#175).

Une source qui se tait ou disparaît pendant que les autres capturent ne doit
plus passer pour une capture saine : l'évaluation distingue silence (trames
qui circulent), démarrage, blocage partiel et disparition, avec horloge
CLOCK_BOOTTIME contrôlée.
"""

import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, audio, store
from ambient.api_models import DoctorResponse
from ambient.diagnostics import CAPTURE_FRAME_WINDOW_S, doctor

TICK = 1_000_000.0  # horloge CLOCK_BOOTTIME contrôlée
MIC = "alsa_input.usb-Micro_USB_1234.mono-fallback"
CAM = "bluez_input.AA_BB_CC_DD_EE_FF.mono-fallback"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()
    monkeypatch.setattr(audio, "elapsed", lambda: TICK)


def configure(sources, record=True):
    with store.db(True) as d:
        s = store.settings(d)
        s.record = record
        s.sources = list(sources)
        d.execute("update config set value=? where id=1", (s.model_dump_json(),))


def track(last, frames_read=100):
    return {
        "frames_read": frames_read,
        "frames_lost": 0,
        "write_errors": 0,
        "restarts": 0,
        "last": last,
    }


def publish(wanted, tracks, state="ok", cause=None, frames_read=100, age_s=0.0):
    stats = {
        "state": state,
        "cause": cause,
        "frames_read": frames_read,
        "frames_lost": 0,
        "track_restarts": 0,
        "write_errors": 0,
        "wanted": sorted(wanted),
        "tracks": tracks,
        "updated": time.time() - age_s,
    }
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('capture:stats',?)",
            (json.dumps(stats),),
        )


def publish_pcm(ticks):
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('pcm',?)", (json.dumps(ticks),)
        )


def assessment():
    return doctor()["capture_assessment"]


def test_two_sources_flowing_is_ok():
    configure([MIC, CAM])
    publish({MIC, CAM}, {MIC: track(TICK - 1), CAM: track(TICK - 2)})
    publish_pcm([TICK - 1, TICK - 2])
    report = doctor()
    assert report["capture_assessment"] == "capture_ok"
    assert report["capture_sources"][MIC]["status"] == "ok"
    assert report["capture_sources"][CAM]["status"] == "ok"


def test_partial_interruption_is_source_blocked():
    """Constat #175 : une trame récente et une vieille de 4,5 s donnaient
    1 flux mais capture_ok (seuil 4 s)."""
    configure([MIC, CAM])
    publish({MIC, CAM}, {MIC: track(TICK - 1), CAM: track(TICK - 4.5)})
    publish_pcm([TICK - 1, TICK - 4.5])
    report = doctor()
    assert report["capture_assessment"] == "capture_source_blocked"
    assert report["capture_sources"][CAM]["status"] == "blocked"
    assert report["capture_sources"][CAM]["silent_s"] == pytest.approx(4.5, abs=0.2)
    assert report["capture_sources"][MIC]["status"] == "ok"


def test_blocked_boundary_uses_frame_window():
    configure([MIC, CAM])
    fresh = TICK - CAPTURE_FRAME_WINDOW_S + 0.5
    stale = TICK - CAPTURE_FRAME_WINDOW_S - 0.5
    publish({MIC, CAM}, {MIC: track(fresh), CAM: track(stale)})
    publish_pcm([fresh, stale])
    assert assessment() == "capture_source_blocked"
    publish({MIC, CAM}, {MIC: track(fresh), CAM: track(fresh)})
    publish_pcm([fresh, fresh])
    assert assessment() == "capture_ok"


def test_source_disappearance_is_source_lost():
    """Une source configurée qui disparaît de l'énumération pendant que
    l'autre capture : perte détectée même si les compteurs agrégés sont sains."""
    configure([MIC, CAM])
    publish({MIC}, {MIC: track(TICK - 1)})
    publish_pcm([TICK - 1])
    report = doctor()
    assert report["capture_assessment"] == "capture_source_lost"
    assert report["capture_sources"][CAM] == {"status": "lost", "silent_s": None}
    assert report["capture_sources"][MIC]["status"] == "ok"


def test_voluntary_removal_is_not_a_loss():
    """Retirer une source de la configuration n'est pas une disparition."""
    configure([MIC])
    publish({MIC}, {MIC: track(TICK - 1)})
    publish_pcm([TICK - 1])
    report = doctor()
    assert report["capture_assessment"] == "capture_ok"
    assert CAM not in (report["capture_sources"] or {})


def test_recovery_after_loss_is_ok():
    configure([MIC, CAM])
    publish({MIC}, {MIC: track(TICK - 1)})
    publish_pcm([TICK - 1])
    assert assessment() == "capture_source_lost"
    # Reprise : la source réapparaît dans l'énumération et capture à nouveau.
    publish({MIC, CAM}, {MIC: track(TICK - 1), CAM: track(TICK - 1)})
    publish_pcm([TICK - 1, TICK - 1])
    assert assessment() == "capture_ok"


def test_recovery_after_partial_blockage_is_ok():
    configure([MIC, CAM])
    publish({MIC, CAM}, {MIC: track(TICK - 1), CAM: track(TICK - 10)})
    publish_pcm([TICK - 1, TICK - 10])
    assert assessment() == "capture_source_blocked"
    publish({MIC, CAM}, {MIC: track(TICK - 1), CAM: track(TICK - 1)})
    publish_pcm([TICK - 1, TICK - 1])
    assert assessment() == "capture_ok"


def test_startup_without_frames_is_starting():
    configure([MIC])
    publish({MIC}, {MIC: track(TICK - 2, frames_read=0)}, frames_read=0)
    publish_pcm([TICK - 2])
    report = doctor()
    assert report["capture_assessment"] == "capture_starting"
    assert report["capture_sources"][MIC]["status"] == "starting"


def test_one_starting_source_keeps_aggregate_ok():
    """Démarrage d'une source pendant que l'autre capture : pas d'alerte
    agregée, le détail par source distingue le démarrage."""
    configure([MIC, CAM])
    publish(
        {MIC, CAM},
        {MIC: track(TICK - 1), CAM: track(TICK - 2, frames_read=0)},
    )
    publish_pcm([TICK - 1, TICK - 2])
    report = doctor()
    assert report["capture_assessment"] == "capture_ok"
    assert report["capture_sources"][CAM]["status"] == "starting"


def test_total_blockage_remains_capture_blocked():
    """Toutes les sources muettes : capture_blocked prime sur le détail."""
    configure([MIC, CAM])
    publish({MIC, CAM}, {MIC: track(TICK - 60), CAM: track(TICK - 60)})
    publish_pcm([TICK - 60, TICK - 60])
    assert assessment() == "capture_blocked"


def test_voluntary_stop_is_capture_stopped():
    configure([MIC, CAM], record=False)
    publish({MIC, CAM}, {MIC: track(TICK - 1), CAM: track(TICK - 1)})
    publish_pcm([TICK - 1, TICK - 1])
    assert assessment() == "capture_stopped"


def test_enum_error_is_not_flagged_as_loss():
    configure([MIC, CAM])
    publish({MIC}, {MIC: track(TICK - 1)}, cause="enum_error")
    publish_pcm([TICK - 1])
    report = doctor()
    assert report["capture_assessment"] == "capture_enum_error"
    assert CAM not in (report["capture_sources"] or {})


def test_old_format_stats_have_no_per_source_status():
    """Statistiques publiées sans ``wanted``/``last`` : aucun statut par
    source, évaluation inchangée (compatibilité ascendante)."""
    configure([MIC, CAM])
    stats = {
        "state": "ok",
        "cause": None,
        "frames_read": 100,
        "frames_lost": 0,
        "track_restarts": 0,
        "write_errors": 0,
        "tracks": {},
        "updated": time.time(),
    }
    with store.db(True) as d:
        d.execute(
            "insert or replace into runtime values('capture:stats',?)",
            (json.dumps(stats),),
        )
    publish_pcm([TICK - 1])
    report = doctor()
    assert report["capture_assessment"] == "capture_ok"
    assert report["capture_sources"] is None


def test_publish_includes_wanted_and_per_track_last():
    tracks = {
        MIC: SimpleNamespace(
            frames_read=10, frames_lost=0, write_errors=0, restarts=0, last=TICK - 3
        )
    }
    audio.publish_capture_stats(tracks, {}, True, {MIC, CAM})
    with store.db() as d:
        stats = json.loads(
            d.execute(
                "select value from runtime where key='capture:stats'"
            ).fetchone()[0]
        )
    assert stats["wanted"] == sorted([MIC, CAM])
    assert stats["tracks"][MIC]["last"] == TICK - 3


def test_new_assessments_validate_against_api_model():
    """Les nouveaux états et le détail par source passent la validation
    DoctorResponse (contrat API)."""
    configure([MIC, CAM])
    publish({MIC}, {MIC: track(TICK - 1)})
    publish_pcm([TICK - 1])
    report = doctor()
    assert report["capture_assessment"] == "capture_source_lost"
    DoctorResponse.model_validate(report)
    client = TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )
    body = client.get("/api/v1/status").json()
    assert body["capture_assessment"] == "capture_source_lost"
    assert body["capture_sources"][CAM]["status"] == "lost"
