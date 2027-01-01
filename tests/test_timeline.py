from datetime import UTC, datetime, timedelta

import pytest

from ambient import audio, core, store
from ambient.config import SAMPLE_RATE, AudioConfig
from ambient.timeline import AudioReference, get_reference
from ambient.vad import EnergyVADSegmenter


class Clock:
    offset = 1000

    def timestamp(self, tick):
        return 1000 + tick


class Stdout:
    def __init__(self, frames):
        self.frames = iter(frames)

    def read(self, size):
        return next(self.frames, b"")


class Process:
    def __init__(self, frames):
        self.stdout = Stdout(frames)
        self.killed = False

    def kill(self):
        self.killed = True


class PreviewStub:
    next_id = 0

    def __init__(self, start, first_tick=None):
        self.id = f"{PreviewStub.next_id:032x}"
        PreviewStub.next_id += 1
        self.closed = False

    def close(self):
        self.closed = True

    def feed(self, data):
        pass


def pcm_frame(value: int, samples: int = 320) -> bytes:
    return value.to_bytes(2, "little", signed=True) * samples


def make_track(monkeypatch, frames):
    monkeypatch.setattr(audio, "elapsed", lambda: 10.0)
    track = audio.Track.__new__(audio.Track)
    track.clock = Clock()
    track.name = "mic"
    track.timeline = audio.CaptureTimeline(track.clock, "track-a")
    track.last = track.timeline.last_tick
    track.p = Process(frames)
    return track


def capture_saves(monkeypatch):
    calls = []
    monkeypatch.setattr(audio, "Preview", PreviewStub)
    monkeypatch.setattr(audio.latency, "close_clip", lambda aid: None)

    def save(pcm, source, start, sid=None, aid=None, reference=None):
        calls.append(
            dict(pcm=pcm, source=source, start=start, sid=sid, aid=aid, reference=reference)
        )
        return 1

    monkeypatch.setattr(audio, "save", save)
    return calls


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()


def test_capture_timeline_uses_samples_during_slow_reads(monkeypatch):
    monkeypatch.setattr(audio, "elapsed", lambda: 10.0)
    timeline = audio.CaptureTimeline(Clock(), "track-a")
    first = timeline.frame(10.0, 320)
    second = timeline.frame(14.9, 320)
    third = timeline.frame(15.0, 320)
    assert first.start_sample == 0
    assert second.start_sample == 320
    assert third.start_sample == 640
    assert second.timestamp - first.timestamp == timedelta(milliseconds=20)
    assert third.timestamp - second.timestamp == timedelta(milliseconds=20)
    assert not second.reset
    assert first.clock_domain == second.clock_domain == third.clock_domain


def test_capture_timeline_suspend_starts_a_new_epoch(monkeypatch):
    monkeypatch.setattr(audio, "elapsed", lambda: 10.0)
    timeline = audio.CaptureTimeline(Clock(), "track-a")
    first = timeline.frame(10.0, 320)
    resumed = timeline.frame(400.0, 320)
    assert resumed.reset is True
    assert resumed.start_sample == 0
    assert resumed.clock_domain != first.clock_domain
    assert resumed.timestamp == datetime.fromtimestamp(1400, UTC)
    assert resumed.timestamp - first.timestamp > timedelta(minutes=5)


def test_multisource_timelines_share_unix_but_not_sample_domains(monkeypatch):
    monkeypatch.setattr(audio, "elapsed", lambda: 10.0)
    left = audio.CaptureTimeline(Clock(), "track-a")
    right = audio.CaptureTimeline(Clock(), "track-b")
    left_frame = left.frame(10.0, 320)
    right_frame = right.frame(10.0, 320)
    assert left_frame.timestamp == right_frame.timestamp
    assert left_frame.start_sample == right_frame.start_sample == 0
    assert left_frame.clock_domain != right_frame.clock_domain


def test_track_read_preserves_continuous_speech_during_slow_reads(monkeypatch):
    frames = [pcm_frame(1000) for _ in range(1600)]
    track = make_track(monkeypatch, frames)
    calls = capture_saves(monkeypatch)
    ticks = iter(10.0 + index * 0.001 for index in range(len(frames)))
    monkeypatch.setattr(audio, "elapsed", lambda: next(ticks))
    track.read()
    assert track.p.killed is True
    assert len(calls) == 2
    first, second = [call["reference"] for call in calls]
    assert (first.start_sample, first.end_sample) == (0, 480000)
    assert (second.start_sample, second.end_sample) == (480000, 512000)
    assert first.start_unix == pytest.approx(1010.0)
    assert second.start_unix == pytest.approx(1040.0)
    assert first.clock_domain == second.clock_domain
    assert first.forced_max_duration is True
    assert second.forced_max_duration is False
    reconstructed = b"".join(
        call["pcm"][call["reference"].lead_in_samples * 2 :] for call in calls
    )
    assert reconstructed == b"".join(frames)


def test_track_read_separates_sample_domains_after_suspend(monkeypatch):
    frames = [pcm_frame(1000) for _ in range(40)]
    track = make_track(monkeypatch, frames)
    calls = capture_saves(monkeypatch)
    ticks = iter(
        [10.0 + index * 0.02 for index in range(20)]
        + [400.0 + index * 0.02 for index in range(20)]
    )
    monkeypatch.setattr(audio, "elapsed", lambda: next(ticks))
    track.read()
    assert len(calls) == 2
    first, second = [call["reference"] for call in calls]
    assert first.clock_domain != second.clock_domain
    assert first.start_sample == second.start_sample == 0
    assert first.end_sample == second.end_sample == 6400
    assert second.start_unix - first.start_unix >= 390


def test_overlap_metadata_reassembles_a_forced_mid_word_cut():
    cfg = AudioConfig(
        vad_min_rms=100,
        vad_min_speech_ms=100,
        vad_end_silence_ms=200,
        vad_pre_roll_ms=0,
        vad_max_segment_seconds=1.0,
        stt_chunk_overlap_ms=200,
    )
    vad = EnergyVADSegmenter(cfg)
    start = datetime.now(UTC)
    pcm = b"".join(pcm_frame(1000 + index) for index in range(70))
    completed = []
    for index in range(70):
        completed.extend(
            vad.feed(
                pcm_frame(1000 + index),
                start + timedelta(milliseconds=20 * index),
                index * 320,
                "capture-test:0",
            )
        )
    final = vad.flush()
    if final:
        completed.append(final)
    assert len(completed) == 2
    first, second = completed
    assert first.forced_max_duration is True
    assert first.trailing_overlap_ms == 200
    assert second.leading_overlap_ms == 200
    assert second.start_sample == first.end_sample - 3200
    overlap_samples = second.leading_overlap_ms * SAMPLE_RATE // 1000
    assert first.pcm + second.pcm[overlap_samples * 2 :] == pcm
    first_ref = AudioReference.from_segment(first, "mic", "source-relative")
    second_ref = AudioReference.from_segment(second, "mic", "source-relative")
    assert first_ref.trailing_overlap_samples == 3200
    assert second_ref.leading_overlap_samples == 3200
    assert first_ref.forced_max_duration is True
    assert first_ref.vad_version == "energy-v1"
    assert first_ref.segmentation_version == 2


def test_legacy_migration_preserves_schema_and_unknown_offsets():
    with store.db(True) as d:
        sid = core.create(d)
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            ("a" * 32, sid, "import", 12.5, 1280, "b" * 64),
        )
        d.execute(
            "insert into assets(id,sid,start) values(?,?,?)",
            ("c" * 32, sid, 0),
        )
        schema = [tuple(row) for row in d.execute("select type,name,sql from sqlite_master order by name")]
    store.init()
    with store.db() as d:
        imported = get_reference(d, "a" * 32)
        unknown = get_reference(d, "c" * 32)
        assert [tuple(row) for row in d.execute("select type,name,sql from sqlite_master order by name")] == schema
        assert d.execute("pragma user_version").fetchone()[0] == store.SCHEMA_VERSION
    assert imported.legacy is True
    assert imported.time_base == "source-relative"
    assert imported.start_sample is None
    assert imported.end_sample is None
    assert imported.start_unix is None
    assert imported.legacy_start == 12.5
    assert imported.legacy_ms == 1280
    assert unknown.source == "unknown"
    assert unknown.pcm_samples == 0
    assert unknown.legacy_ms is None


def test_transcript_exposes_absolute_and_relative_time_bases():
    with store.db(True) as d:
        import_sid = core.create(d, "Import")
        live_sid = core.create(d, "Live")
    segment = audio.segment_speech(pcm_frame(1000) * 150)[0]
    import_ref = AudioReference.from_segment(segment, "import", "source-relative")
    audio.save(
        segment.pcm,
        "import",
        segment.start_sample / SAMPLE_RATE,
        import_sid,
        "a" * 32,
        import_ref,
    )
    live_ref = AudioReference(
        source="mic",
        clock_domain="capture-test:0",
        time_base="unix",
        start_sample=0,
        end_sample=16000,
        start_unix=100.0,
        pcm_samples=16000,
        segmentation_version=2,
        vad_version="energy-v1",
        frame_ms=20,
        threshold_rms=180.0,
    )
    audio.save(
        b"\x01\x02" * 16000,
        "mic",
        100.0,
        live_sid,
        "b" * 32,
        live_ref,
    )
    with store.db() as d:
        imported = core.transcript(d, import_sid)["passages"][0]
        live = core.transcript(d, live_sid)["passages"][0]
        assert get_reference(d, "a" * 32) == import_ref
        assert get_reference(d, "b" * 32) == live_ref
    assert imported["timeline"]["time_base"] == "source-relative"
    assert imported["timeline"]["start_unix"] is None
    assert live["timeline"]["time_base"] == "unix"
    assert live["timeline"]["start_unix"] == 100.0


def test_session_activity_uses_source_duration_without_synthetic_lead_in():
    reference = AudioReference(
        source="mic",
        clock_domain="capture-test:0",
        time_base="unix",
        start_sample=0,
        end_sample=16000,
        start_unix=100.0,
        pcm_samples=20480,
        lead_in_samples=4480,
        segmentation_version=2,
        vad_version="energy-v1",
        frame_ms=20,
        threshold_rms=180.0,
    )
    audio.save(
        b"\x01\x02" * 20480,
        "mic",
        100.0,
        aid="d" * 32,
        reference=reference,
    )
    with store.db() as d:
        asset = d.execute("select sid from assets where id=?", ("d" * 32,)).fetchone()
        assert core.session(d, asset["sid"])["active"] == 101.0
