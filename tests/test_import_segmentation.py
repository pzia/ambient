import array
import io
import subprocess as sp
import wave
from datetime import UTC, datetime, timedelta

import pytest

from ambient import audio
from ambient.config import SAMPLE_RATE, AudioConfig
from ambient.jobs import add_decoder_noise
from ambient.store import init
from ambient.vad import EnergyVADSegmenter

FRAME_BYTES = audio.FRAME_SAMPLES * 2
HEAD_SAMPLES = audio.HEAD_SILENCE_SAMPLES


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * audio.FRAME_SAMPLES


SPEECH = pcm_frame(1000)
SILENCE = pcm_frame(0)
ZEROS = b"\x00" * FRAME_BYTES


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    init()


def source_pcm(segment) -> bytes:
    return segment.pcm[segment.lead_in_samples * 2 :]


def test_segment_speech_splits_at_long_pause():
    pcm = SPEECH * 150 + SILENCE * 150 + SPEECH * 150
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    first, second = segments
    assert (first.start_sample, first.end_sample) == (0, 80000)
    assert (second.start_sample, second.end_sample) == (91840, 144000)
    omitted = pcm[first.end_sample * 2 : second.start_sample * 2]
    assert omitted == SILENCE * (len(omitted) // FRAME_BYTES)
    for segment in segments:
        assert segment.pcm[: HEAD_SAMPLES * 2] == b"\x00" * (HEAD_SAMPLES * 2)
        assert source_pcm(segment) == pcm[
            segment.start_sample * 2 : segment.end_sample * 2
        ]


def test_segment_speech_no_split_on_short_pause():
    pcm = SPEECH * 150 + SILENCE * 20 + SPEECH * 150
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    assert segments[0].start_sample == 0
    assert segments[0].end_sample == len(pcm) // 2
    assert source_pcm(segments[0]) == pcm


def test_segment_speech_all_silence_returns_empty():
    assert audio.segment_speech(SILENCE * 100) == []


def test_segment_speech_long_leading_silence_reduced():
    pcm = SILENCE * 200 + SPEECH * 150
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    segment = segments[0]
    assert (segment.start_sample, segment.end_sample) == (59840, 112000)
    assert pcm[: segment.start_sample * 2] == SILENCE * 187
    assert source_pcm(segment) == pcm[segment.start_sample * 2 :]


def test_segment_speech_prefix_when_starts_with_speech():
    pcm = SPEECH * 150
    segments = audio.segment_speech(pcm)
    assert len(segments) == 1
    segment = segments[0]
    assert segment.start_sample == 0
    assert segment.lead_in_samples == HEAD_SAMPLES
    assert segment.pcm[: HEAD_SAMPLES * 2] == ZEROS * audio.HEAD_SILENCE_FRAMES
    assert source_pcm(segment) == pcm


def test_segment_speech_max_duration_preserves_every_sample():
    pcm = SPEECH * 1600
    segments = audio.segment_speech(pcm)
    assert len(segments) == 2
    first, second = segments
    assert first.forced_max_duration is True
    assert first.end_sample == 30 * SAMPLE_RATE
    assert second.start_sample == first.end_sample
    assert second.end_sample == len(pcm) // 2
    assert b"".join(source_pcm(segment) for segment in segments) == pcm


def test_live_and_import_share_segmentation_and_offsets():
    pcm = SPEECH * 1750
    vad = EnergyVADSegmenter(AudioConfig())
    start = datetime.now(UTC)
    live = []
    for index in range(1750):
        live.extend(
            vad.feed(
                SPEECH,
                start + timedelta(milliseconds=20 * index),
                index * audio.FRAME_SAMPLES,
                "capture-test:0",
            )
        )
    final = vad.flush()
    if final:
        live.append(final)
    live = [audio.with_lead_in(segment) for segment in live]
    imported = audio.segment_speech(pcm, "capture-test:0")
    assert len(live) == len(imported) == 2
    for left, right in zip(live, imported, strict=True):
        assert left.pcm == right.pcm
        assert left.start_sample == right.start_sample
        assert left.end_sample == right.end_sample
        assert left.forced_max_duration == right.forced_max_duration
        assert left.leading_overlap_ms == right.leading_overlap_ms
        assert left.trailing_overlap_ms == right.trailing_overlap_ms
        assert left.threshold_rms == right.threshold_rms


def test_reference_wav_offsets_are_sample_exact():
    pcm = SPEECH * 1600
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        wav.writeframes(pcm)
    buffer.seek(0)
    with wave.open(buffer, "rb") as wav:
        decoded = wav.readframes(wav.getnframes())
    segments = audio.segment_speech(decoded)
    assert b"".join(source_pcm(segment) for segment in segments) == decoded
    for segment in segments:
        assert source_pcm(segment) == decoded[
            segment.start_sample * 2 : segment.end_sample * 2
        ]


def test_decode_bounded_uses_speech_segments(monkeypatch):
    pcm = SPEECH * 1600

    def fake_run(cmd, **kwargs):
        assert cmd[0] == "ffmpeg"
        return sp.CompletedProcess(cmd, 0, stdout=pcm)

    monkeypatch.setattr(audio.sp, "run", fake_run)
    calls = []
    monkeypatch.setattr(
        audio,
        "save",
        lambda data, source, start, sid=None, aid=None, reference=None: calls.append(
            (data, source, start, sid, reference)
        ),
    )

    sid = audio.decode_bounded(io.BytesIO(b"wav"))

    assert len(calls) == 2
    assert [call[2] for call in calls] == [0.0, 30.0]
    for data, source, start, call_sid, reference in calls:
        assert source == "import"
        assert call_sid == sid
        assert reference.time_base == "source-relative"
        assert reference.start_unix is None
        assert reference.clock_domain == f"import-pcm-v2:{sid}"
        assert reference.start_sample == round(start * SAMPLE_RATE)
        assert reference.pcm_samples == len(data) // 2
        assert reference.lead_in_samples == HEAD_SAMPLES


def test_add_decoder_noise_adds_low_level_noise():
    pcm = b"\x00" * (1600 * 2)
    noisy = add_decoder_noise(pcm, rms=12.0)
    assert len(noisy) == len(pcm)
    assert noisy != pcm
    assert add_decoder_noise(pcm, rms=12.0) == noisy
    samples = array.array("h")
    samples.frombytes(noisy)
    actual = (sum(x * x for x in samples) / len(samples)) ** 0.5
    assert 8 < actual < 18


def test_add_decoder_noise_disabled():
    pcm = SPEECH * 10
    assert add_decoder_noise(pcm, rms=0) == pcm
    assert add_decoder_noise(pcm, rms=-1) == pcm
