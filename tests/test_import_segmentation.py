"""Tests du contournement tinyasr #107 (ticket #48).

Segmentation des imports aux silences >= 0,32 s et silence en tête systématique
pour Tiny, pour éviter les transcriptions vides quand un segment commence en
plein milieu de parole ou après une pause interne.
"""

import subprocess as sp

import pytest

from ambient import audio
from ambient.store import init

FRAME_BYTES = audio.FRAME_SAMPLES * 2
HEAD_FRAMES = audio.HEAD_SILENCE_FRAMES  # 7 trames = ~0,28 s


def pcm_frame(value: int) -> bytes:
    """Une trame de 40 ms à 16 kHz avec des échantillons constants."""
    return value.to_bytes(2, "little", signed=True) * audio.FRAME_SAMPLES


SPEECH = pcm_frame(1000)  # RMS 1000 >= 180 : voiced
SILENCE = pcm_frame(0)  # RMS 0 : non voiced
ZEROS = b"\x00" * FRAME_BYTES


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    init()


def test_segment_speech_splits_at_long_pause():
    """Une pause >= 0,32 s produit deux segments avec lead-in systématique."""
    pcm = SPEECH * 10 + SILENCE * 10 + SPEECH * 10
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    start1, seg1 = segments[0]
    start2, seg2 = segments[1]
    assert start1 == 0.0
    # Premier segment : 15 trames + 7 trames de silence ajoutées en tête.
    assert len(seg1) == (15 + HEAD_FRAMES) * FRAME_BYTES
    assert seg1[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES
    # Second segment : pré-roll de 3 trames (frame 17) + 7 trames ajoutées.
    assert start2 == pytest.approx(17 * 0.04)
    assert len(seg2) == (13 + HEAD_FRAMES) * FRAME_BYTES
    assert seg2[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES


def test_segment_speech_no_split_on_short_pause():
    """Une pause < 0,32 s ne coupe pas le segment."""
    pcm = SPEECH * 10 + SILENCE * 5 + SPEECH * 10
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    assert segments[0][0] == 0.0
    assert len(segments[0][1]) == (25 + HEAD_FRAMES) * FRAME_BYTES


def test_segment_speech_all_silence_returns_empty():
    """Un PCM sans parole ne produit aucun segment."""
    assert audio.segment_speech(SILENCE * 30) == []


def test_segment_speech_long_leading_silence_reduced_to_pre_roll():
    """Un long silence initial est réduit à un court pré-roll avant la parole,
    puis le lead-in systématique de ~0,3 s est ajouté."""
    pcm = SILENCE * 50 + SPEECH * 10
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    start, seg = segments[0]
    # Coupe au milieu du silence initial (frame 25), puis pré-roll de 3 trames
    # avant la parole (frame 50) : frame 47. + 7 trames de zéros en tête.
    assert start == pytest.approx(47 * 0.04)
    assert len(seg) == (13 + HEAD_FRAMES) * FRAME_BYTES
    assert seg[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES


def test_segment_speech_prefix_when_starts_with_speech():
    """Un segment qui commence par la parole reçoit aussi le lead-in :
    sans silence en tête, le VAD de Tiny ne s'ouvre pas (#107, bug 1)."""
    pcm = SPEECH * 20
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    start, seg = segments[0]
    assert start == 0.0
    assert len(seg) == (20 + HEAD_FRAMES) * FRAME_BYTES
    assert seg[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES
    assert seg[HEAD_FRAMES * FRAME_BYTES :] == pcm


def test_decode_bounded_uses_speech_segments(monkeypatch):
    """decode_bounded segmente aux pauses au lieu de blocs fixes de 10 s."""
    pcm = SPEECH * 25 + SILENCE * 25 + SPEECH * 25  # 3 s, pause de 1 s au milieu

    def fake_run(cmd, **kwargs):
        assert cmd[0] == "ffmpeg"
        return sp.CompletedProcess(cmd, 0, stdout=pcm)

    monkeypatch.setattr(audio.sp, "run", fake_run)
    calls = []
    monkeypatch.setattr(
        audio,
        "save",
        lambda data, source, start, sid=None, aid=None: calls.append((start, len(data))),
    )

    import io

    audio.decode_bounded(io.BytesIO(b"wav"))

    assert len(calls) == 2
    starts = [c[0] for c in calls]
    assert starts[0] == 0.0
    assert starts[1] == pytest.approx(47 * 0.04)
    # Segments : 37 trames + 7 de lead-in, puis 28 trames + 7 de lead-in.
    assert calls[0][1] == (37 + HEAD_FRAMES) * FRAME_BYTES
    assert calls[1][1] == (28 + HEAD_FRAMES) * FRAME_BYTES
    # Plus de découpage fixe en blocs de 320000 octets
    assert all(size < 320000 for _, size in calls)
