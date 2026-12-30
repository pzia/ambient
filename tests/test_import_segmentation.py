"""Tests du contournement tinyasr #107 (ticket #48).

Segmentation des imports aux silences >= 0,32 s et silence en tête pour Tiny,
pour éviter les transcriptions vides quand un segment commence en plein milieu
de parole ou après une pause interne.
"""

import subprocess as sp

import pytest

from ambient import audio
from ambient.store import init

FRAME_BYTES = audio.FRAME_SAMPLES * 2


def pcm_frame(value: int) -> bytes:
    """Une trame de 40 ms à 16 kHz avec des échantillons constants."""
    return value.to_bytes(2, "little", signed=True) * audio.FRAME_SAMPLES


SPEECH = pcm_frame(1000)  # RMS 1000 >= 180 : voiced
SILENCE = pcm_frame(0)  # RMS 0 : non voiced


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    init()


def test_segment_speech_splits_at_long_pause():
    """Une pause >= 0,32 s produit deux segments avec des débuts cohérents."""
    pcm = SPEECH * 10 + SILENCE * 10 + SPEECH * 10
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    start1, seg1 = segments[0]
    start2, seg2 = segments[1]
    assert start1 == 0.0
    # Premier segment : commence par la parole, pas de préfixe ajouté.
    assert len(seg1) == 15 * FRAME_BYTES
    # Second segment : pré-roll de 3 trames (frame 17), silence en tête court
    # (3 trames) complété à HEAD_SILENCE_FRAMES (7) : +4 trames de zéros.
    assert start2 == pytest.approx(17 * 0.04)
    assert len(seg2) == 17 * FRAME_BYTES
    assert seg2[: 4 * FRAME_BYTES] == b"\x00" * (4 * FRAME_BYTES)


def test_segment_speech_no_split_on_short_pause():
    """Une pause < 0,32 s ne coupe pas le segment."""
    pcm = SPEECH * 10 + SILENCE * 5 + SPEECH * 10
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    assert segments[0][0] == 0.0
    assert len(segments[0][1]) == 25 * FRAME_BYTES


def test_segment_speech_all_silence_returns_empty():
    """Un PCM sans parole ne produit aucun segment."""
    assert audio.segment_speech(SILENCE * 30) == []


def test_segment_speech_long_leading_silence_reduced_to_pre_roll():
    """Un long silence initial est réduit à un court pré-roll avant la parole,
    pour que Tiny n'attende pas un silence trop long pour écrire."""
    pcm = SILENCE * 50 + SPEECH * 10
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    start, seg = segments[0]
    # Coupe au milieu du silence initial (frame 25), puis pré-roll de 3 trames
    # avant la parole (frame 50) : frame 47. Silence en tête court (3 trames)
    # complété à 7 trames : +4 trames de zéros.
    assert start == pytest.approx(47 * 0.04)
    assert len(seg) == 17 * FRAME_BYTES
    assert seg[: 4 * FRAME_BYTES] == b"\x00" * (4 * FRAME_BYTES)


def test_segment_speech_no_prefix_when_starts_with_speech():
    """Un segment qui commence directement par la parole n'est pas préfixé."""
    pcm = SPEECH * 20
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    start, seg = segments[0]
    assert start == 0.0
    assert seg == pcm  # inchangé, pas de silence ajouté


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
    # Second segment : préfixe conditionnel de 4 trames (silence court complété)
    assert calls[1][1] == 32 * FRAME_BYTES
    # Plus de découpage fixe en blocs de 320000 octets
    assert all(size < 320000 for _, size in calls)
