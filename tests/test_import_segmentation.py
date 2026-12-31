"""Tests de segmentation des imports et du bruit décodeur (tickets #48, #75).

Segmentation aux pauses >= 2 s avec durée max de 30 s, lead-in systématique
de ~0,3 s en tête de chaque segment, et bruit de fond très faible ajouté au
signal envoyé au décodeur TinyASR.
"""

import array
import subprocess as sp

import pytest

from ambient import audio
from ambient.jobs import add_decoder_noise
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
    """Une pause >= 2 s produit deux segments avec lead-in systématique."""
    pcm = SPEECH * 60 + SILENCE * 60 + SPEECH * 60  # pause de 2,4 s
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    start1, seg1 = segments[0]
    start2, seg2 = segments[1]
    assert start1 == 0.0
    # Segment 1 : 90 trames (coupe au milieu de la pause, frame 90) + 7 lead-in.
    assert len(seg1) == (90 + HEAD_FRAMES) * FRAME_BYTES
    assert seg1[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES
    # Segment 2 : pré-roll de 3 trames avant la parole (frame 120) -> frame 117.
    assert start2 == pytest.approx(117 * 0.04)
    assert len(seg2) == (63 + HEAD_FRAMES) * FRAME_BYTES
    assert seg2[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES


def test_segment_speech_no_split_on_short_pause():
    """Une pause < 2 s ne coupe pas le segment (conserve le contexte)."""
    pcm = SPEECH * 60 + SILENCE * 10 + SPEECH * 60  # pause de 0,4 s
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    assert segments[0][0] == 0.0
    assert len(segments[0][1]) == (130 + HEAD_FRAMES) * FRAME_BYTES


def test_segment_speech_all_silence_returns_empty():
    """Un PCM sans parole ne produit aucun segment."""
    assert audio.segment_speech(SILENCE * 100) == []


def test_segment_speech_long_leading_silence_reduced():
    """Un long silence initial est réduit à un pré-roll, puis lead-in ajouté."""
    pcm = SILENCE * 100 + SPEECH * 60
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    start, seg = segments[0]
    # Coupe au milieu du silence initial (frame 50), pré-roll de 3 trames
    # avant la parole (frame 100) -> frame 97. + 7 trames de lead-in.
    assert start == pytest.approx(97 * 0.04)
    assert len(seg) == (63 + HEAD_FRAMES) * FRAME_BYTES
    assert seg[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES


def test_segment_speech_prefix_when_starts_with_speech():
    """Un segment qui commence par la parole reçoit aussi le lead-in."""
    pcm = SPEECH * 60
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    start, seg = segments[0]
    assert start == 0.0
    assert len(seg) == (60 + HEAD_FRAMES) * FRAME_BYTES
    assert seg[: HEAD_FRAMES * FRAME_BYTES] == ZEROS * HEAD_FRAMES
    assert seg[HEAD_FRAMES * FRAME_BYTES :] == pcm


def test_segment_speech_max_duration_forces_split():
    """Un segment de plus de 30 s est subdivisé (coupe forcée)."""
    pcm = SPEECH * 800  # 32 s de parole continue, sans pause
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    # Coupe forcée à MAX_SEGMENT_FRAMES (750) : pas de pause naturelle trouvée.
    assert len(segments[0][1]) == (750 + HEAD_FRAMES) * FRAME_BYTES
    assert len(segments[1][1]) == (50 + HEAD_FRAMES) * FRAME_BYTES
    assert segments[0][0] == 0.0
    assert segments[1][0] == pytest.approx(750 * 0.04)


def test_segment_speech_forced_cut_prefers_natural_pause():
    """La coupe forcée à 30 s privilégie une pause dans les 2 s précédents."""
    # 700 trames de parole, pause de 10 trames (0,4 s), puis 100 trames.
    pcm = SPEECH * 700 + SILENCE * 10 + SPEECH * 100
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    # Coupe au milieu de la pause (frame 705), puis pré-roll de 3 trames avant
    # la parole (frame 710) : le segment 2 commence à la frame 707.
    assert segments[1][0] == pytest.approx(707 * 0.04)


def test_decode_bounded_uses_speech_segments(monkeypatch):
    """decode_bounded segmente aux pauses longues au lieu de blocs fixes."""
    pcm = SPEECH * 60 + SILENCE * 60 + SPEECH * 60  # pause de 2,4 s au milieu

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
    assert starts[1] == pytest.approx(117 * 0.04)
    assert calls[0][1] == (90 + HEAD_FRAMES) * FRAME_BYTES
    assert calls[1][1] == (63 + HEAD_FRAMES) * FRAME_BYTES
    # Plus de découpage fixe en blocs de 320000 octets
    assert all(size < 320000 for _, size in calls)


def test_add_decoder_noise_adds_low_level_noise():
    """Le bruit décodeur est présent, de faible amplitude et déterministe."""
    pcm = b"\x00" * (1600 * 2)  # 1600 échantillons de silence numérique
    noisy = add_decoder_noise(pcm, rms=12.0)
    assert len(noisy) == len(pcm)
    assert noisy != pcm
    # Déterministe : même entrée -> même sortie.
    assert add_decoder_noise(pcm, rms=12.0) == noisy
    # Amplitude : RMS proche de la cible (12), très en dessous de la parole.
    a = array.array("h")
    a.frombytes(noisy)
    actual = (sum(x * x for x in a) / len(a)) ** 0.5
    assert 8 < actual < 18


def test_add_decoder_noise_disabled():
    """RMS nul ou négatif ne modifie pas le PCM."""
    pcm = SPEECH * 10
    assert add_decoder_noise(pcm, rms=0) == pcm
    assert add_decoder_noise(pcm, rms=-1) == pcm
