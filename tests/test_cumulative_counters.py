"""Tests des compteurs cumulés après reconnexions audio (#155).

Une même source retirée puis recréée plusieurs fois ne doit ni écraser ni
double-compter ses compteurs : les totaux cumulés depuis le démarrage sont
monotones, et le détail par piste ne mesure que les connexions courantes.
"""

import json
from types import SimpleNamespace

import pytest

from ambient import audio, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def track(frames_read=0, frames_lost=0, write_errors=0, restarts=0):
    return SimpleNamespace(
        frames_read=frames_read,
        frames_lost=frames_lost,
        write_errors=write_errors,
        restarts=restarts,
    )


def test_retire_track_accumulates_same_source():
    retired = {}
    audio.retire_track(retired, "mic", track(frames_read=100, frames_lost=2))
    audio.retire_track(retired, "mic", track(frames_read=50, frames_lost=1, write_errors=3))
    audio.retire_track(retired, "mic", track(frames_read=25, restarts=1))
    assert retired["mic"] == {
        "frames_read": 175,
        "frames_lost": 3,
        "write_errors": 3,
        "restarts": 1,
    }


def test_retire_track_keeps_distinct_sources():
    retired = {}
    audio.retire_track(retired, "mic", track(frames_read=100))
    audio.retire_track(retired, "webcam", track(frames_read=40))
    assert retired["mic"]["frames_read"] == 100
    assert retired["webcam"]["frames_read"] == 40


def published_stats():
    with store.db() as d:
        row = d.execute(
            "select value from runtime where key='capture:stats'"
        ).fetchone()
    return json.loads(row[0])


def test_three_disconnections_exact_sums_no_double_counting():
    """Trois déconnexions de la même source, avec une seconde source active."""
    retired = {}
    # Incarnation 1 de « mic » : lue puis perdue partiellement, retirée.
    audio.retire_track(retired, "mic", track(frames_read=100, frames_lost=2))
    # Incarnation 2 : erreurs d'écriture, retirée.
    audio.retire_track(retired, "mic", track(frames_read=60, write_errors=3))
    # Incarnation 3 : toujours active au moment du diagnostic.
    active = {"mic": track(frames_read=30, frames_lost=1), "webcam": track(frames_read=500)}
    audio.publish_capture_stats(active, retired, True, {"mic", "webcam"})
    stats = published_stats()
    # Totaux cumulés depuis le démarrage : toutes incarnations, une seule fois.
    assert stats["frames_read"] == 100 + 60 + 30 + 500
    assert stats["frames_lost"] == 2 + 1
    assert stats["write_errors"] == 3
    # Le détail par piste ne mesure que les connexions courantes.
    assert sorted(stats["tracks"]) == ["mic", "webcam"]
    assert stats["tracks"]["mic"]["frames_read"] == 30
    assert stats["tracks"]["webcam"]["frames_read"] == 500


def test_totals_never_decrease_across_retirements():
    retired = {}
    previous_total = 0
    for i, frames in enumerate((100, 60, 30, 10)):
        audio.retire_track(retired, "mic", track(frames_read=frames, frames_lost=i))
        audio.publish_capture_stats({}, retired, True, set())
        total = published_stats()["frames_read"]
        assert total >= previous_total
        previous_total = total
    assert previous_total == 200


def test_active_track_not_counted_twice():
    """Une piste active n'appartient qu'à un seul côté de la somme."""
    retired = {}
    audio.retire_track(retired, "mic", track(frames_read=100))
    active = {"mic": track(frames_read=30)}  # recréée : nouvelle incarnation
    audio.publish_capture_stats(active, retired, True, {"mic"})
    stats = published_stats()
    assert stats["frames_read"] == 130  # 100 (retirée) + 30 (active), pas 160
    assert stats["tracks"]["mic"]["frames_read"] == 30
