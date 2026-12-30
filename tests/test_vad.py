from __future__ import annotations

import array
import unittest
from datetime import UTC, datetime, timedelta

from ambient.config import AudioConfig
from ambient.vad import EnergyVADSegmenter


def frame(amplitude: int, samples: int = 320) -> bytes:
    return array.array("h", [amplitude] * samples).tobytes()


class VadTests(unittest.TestCase):
    def test_silence_does_not_create_segment(self) -> None:
        cfg = AudioConfig(
            vad_min_rms=180,
            vad_min_speech_ms=200,
            vad_end_silence_ms=200,
            vad_pre_roll_ms=100,
        )
        vad = EnergyVADSegmenter(cfg)
        now = datetime.now(UTC)
        out = []
        for i in range(50):
            out.extend(vad.feed(frame(20), now + timedelta(milliseconds=20 * i)))
        self.assertEqual(out, [])
        self.assertIsNone(vad.flush())

    def test_speech_then_silence_creates_segment(self) -> None:
        cfg = AudioConfig(
            vad_min_rms=180,
            vad_min_speech_ms=200,
            vad_end_silence_ms=200,
            vad_pre_roll_ms=100,
        )
        vad = EnergyVADSegmenter(cfg)
        now = datetime.now(UTC)
        out = []
        cursor = 0
        for _ in range(10):
            out.extend(vad.feed(frame(30), now + timedelta(milliseconds=20 * cursor)))
            cursor += 1
        for _ in range(20):
            out.extend(vad.feed(frame(1000), now + timedelta(milliseconds=20 * cursor)))
            cursor += 1
        for _ in range(12):
            out.extend(vad.feed(frame(30), now + timedelta(milliseconds=20 * cursor)))
            cursor += 1
        self.assertEqual(len(out), 1)
        self.assertGreaterEqual(out[0].speech_frames, 10)
        self.assertGreater(len(out[0].pcm), 20 * 320 * 2)


if __name__ == "__main__":
    unittest.main()


class VadOverlapTests(unittest.TestCase):
    def test_forced_chunks_overlap_and_progress(self) -> None:
        cfg = AudioConfig(
            vad_min_rms=100,
            vad_min_speech_ms=100,
            vad_end_silence_ms=200,
            vad_pre_roll_ms=0,
            vad_max_segment_seconds=1.0,
            stt_chunk_overlap_ms=200,
        )
        vad = EnergyVADSegmenter(cfg)
        now = datetime.now(UTC)
        completed = []
        for i in range(70):
            completed.extend(
                vad.feed(frame(1000), now + timedelta(milliseconds=20 * i))
            )
        self.assertEqual(len(completed), 1)
        first = completed[0]
        self.assertTrue(first.forced_max_duration)
        self.assertEqual(first.trailing_overlap_ms, 200)
        second = vad.flush()
        self.assertIsNotNone(second)
        assert second is not None
        self.assertEqual(second.leading_overlap_ms, 200)
        self.assertAlmostEqual(
            (second.started_at - first.started_at).total_seconds(), 0.8, places=2
        )

    def test_overlap_seed_alone_does_not_create_second_chunk(self) -> None:
        cfg = AudioConfig(
            vad_min_rms=100,
            vad_min_speech_ms=100,
            vad_end_silence_ms=200,
            vad_pre_roll_ms=0,
            vad_max_segment_seconds=1.0,
            stt_chunk_overlap_ms=200,
        )
        vad = EnergyVADSegmenter(cfg)
        now = datetime.now(UTC)
        completed = []
        for i in range(50):
            completed.extend(
                vad.feed(frame(1000), now + timedelta(milliseconds=20 * i))
            )
        self.assertEqual(len(completed), 1)
        for j in range(10):
            completed.extend(
                vad.feed(frame(0), now + timedelta(milliseconds=1000 + 20 * j))
            )
        self.assertEqual(len(completed), 1)
        self.assertIsNone(vad.flush())


class VadSpeakerContextTests(unittest.TestCase):
    def test_natural_boundary_reuses_speaker_anchor_on_quick_resume(self) -> None:
        cfg = AudioConfig(
            vad_min_rms=100,
            vad_min_speech_ms=100,
            vad_end_silence_ms=200,
            vad_pre_roll_ms=100,
            vad_max_segment_seconds=30.0,
            stt_chunk_overlap_ms=200,
            speaker_context_overlap_ms=400,
            speaker_context_max_gap_ms=1000,
        )
        vad = EnergyVADSegmenter(cfg)
        now = datetime.now(UTC)
        completed = []
        cursor = 0
        for _ in range(20):
            completed.extend(
                vad.feed(frame(1000), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        for _ in range(10):
            completed.extend(
                vad.feed(frame(0), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        self.assertEqual(len(completed), 1)
        first = completed[0]
        # 300 ms de silence supplémentaires puis nouvelle phrase.
        for _ in range(15):
            completed.extend(
                vad.feed(frame(0), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        for _ in range(10):
            completed.extend(
                vad.feed(frame(1000), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        second = vad.flush()
        self.assertIsNotNone(second)
        assert second is not None
        self.assertEqual(second.leading_overlap_ms, 400)
        self.assertLess(
            second.started_at, now + timedelta(milliseconds=20 * (20 + 10 + 15))
        )
        self.assertEqual(second.fresh_speech_frames, 10)
        self.assertAlmostEqual(
            (second.started_at - first.ended_at).total_seconds(), -0.4, places=2
        )

    def test_speaker_anchor_expires_after_long_gap(self) -> None:
        cfg = AudioConfig(
            vad_min_rms=100,
            vad_min_speech_ms=100,
            vad_end_silence_ms=200,
            vad_pre_roll_ms=100,
            speaker_context_overlap_ms=400,
            speaker_context_max_gap_ms=300,
        )
        vad = EnergyVADSegmenter(cfg)
        now = datetime.now(UTC)
        completed = []
        cursor = 0
        for _ in range(20):
            completed.extend(
                vad.feed(frame(1000), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        for _ in range(10):
            completed.extend(
                vad.feed(frame(0), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        self.assertEqual(len(completed), 1)
        for _ in range(30):
            completed.extend(
                vad.feed(frame(0), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        for _ in range(10):
            completed.extend(
                vad.feed(frame(1000), now + timedelta(milliseconds=20 * cursor))
            )
            cursor += 1
        second = vad.flush()
        self.assertIsNotNone(second)
        assert second is not None
        self.assertEqual(second.leading_overlap_ms, 0)
