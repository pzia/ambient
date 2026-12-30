from __future__ import annotations

import array
import unittest
from datetime import datetime, timedelta, timezone

from ambient_transcriber.asr_buffer import ASRBuffer, ASRBufferManager
from ambient_transcriber.config import AudioConfig
from ambient_transcriber.vad import EnergyVADSegmenter, SpeechSegment


def pcm_ms(ms: int, amplitude: int = 1000, *, sample_rate: int = 16000) -> bytes:
    samples = round(sample_rate * ms / 1000)
    return array.array("h", [amplitude] * samples).tobytes()


def region(start: datetime, duration_ms: int, *, leading_overlap_ms: int = 0, fresh_speech_ms: int | None = None) -> SpeechSegment:
    frame_ms = 20
    frames = round(duration_ms / frame_ms)
    speech_frames = round((fresh_speech_ms if fresh_speech_ms is not None else duration_ms) / frame_ms)
    return SpeechSegment(
        pcm=pcm_ms(duration_ms),
        started_at=start,
        ended_at=start + timedelta(milliseconds=duration_ms),
        speech_frames=frames,
        total_frames=frames,
        threshold_rms=200.0,
        forced_max_duration=False,
        leading_overlap_ms=leading_overlap_ms,
        trailing_overlap_ms=0,
        fresh_speech_frames=speech_frames,
    )


class ASRBufferTests(unittest.TestCase):
    def config(self) -> AudioConfig:
        return AudioConfig(
            frame_ms=20,
            asr_buffer_enabled=True,
            asr_min_chunk_seconds=1.0,
            asr_target_chunk_seconds=2.0,
            asr_max_chunk_seconds=3.0,
            asr_flush_idle_seconds=0.5,
            asr_short_flush_idle_seconds=1.0,
            asr_context_overlap_ms=400,
            asr_context_max_gap_ms=2000,
        )

    def test_short_regions_are_aggregated_until_target(self) -> None:
        cfg = self.config()
        buf = ASRBuffer(cfg)
        start = datetime.now(timezone.utc)
        self.assertEqual(buf.add(region(start, 700), received_monotonic=0.0), [])
        out = buf.add(region(start + timedelta(milliseconds=700), 1400), received_monotonic=0.2)
        self.assertEqual(len(out), 1)
        chunk = out[0]
        self.assertEqual(chunk.flush_reason, "target")
        self.assertEqual(chunk.vad_region_count, 2)
        self.assertEqual(chunk.fresh_duration_ms, 2100)
        self.assertEqual(chunk.leading_overlap_ms, 0)

    def test_short_isolated_region_waits_longer(self) -> None:
        cfg = self.config()
        buf = ASRBuffer(cfg)
        start = datetime.now(timezone.utc)
        buf.add(region(start, 600), received_monotonic=10.0)
        self.assertIsNone(buf.flush_due(now_monotonic=10.8))
        chunk = buf.flush_due(now_monotonic=11.1)
        self.assertIsNotNone(chunk)
        assert chunk is not None
        self.assertEqual(chunk.flush_reason, "short-idle")
        self.assertEqual(chunk.fresh_duration_ms, 600)

    def test_vad_leading_overlap_is_trimmed_inside_fresh_buffer(self) -> None:
        cfg = self.config()
        cfg.asr_target_chunk_seconds = 2.8
        buf = ASRBuffer(cfg)
        start = datetime.now(timezone.utc)
        buf.add(region(start, 1000), received_monotonic=0.0)
        # Cette seconde région démarre 200 ms avant la fin de la première et annonce
        # explicitement les 200 ms de contexte du VAD.
        buf.add(region(start + timedelta(milliseconds=800), 1000, leading_overlap_ms=200), received_monotonic=0.2)
        chunk = buf.flush(reason="test", now_monotonic=0.3)
        self.assertIsNotNone(chunk)
        assert chunk is not None
        self.assertEqual(chunk.fresh_duration_ms, 1800)
        self.assertEqual(chunk.vad_region_count, 2)

    def test_context_between_asr_chunks_preserves_real_gap(self) -> None:
        cfg = self.config()
        cfg.asr_target_chunk_seconds = 1.0
        buf = ASRBuffer(cfg)
        start = datetime.now(timezone.utc)
        first = buf.add(region(start, 1000), received_monotonic=0.0)[0]
        self.assertEqual(first.leading_overlap_ms, 0)

        second_start = start + timedelta(milliseconds=1500)  # 500 ms de silence réel.
        second = buf.add(region(second_start, 1000), received_monotonic=0.2)[0]
        self.assertEqual(second.leading_overlap_ms, 400)
        self.assertEqual(second.context_bridge_ms, 500)
        self.assertEqual(second.input_duration_ms, 1900)
        self.assertEqual(second.started_at, start + timedelta(milliseconds=600))
        self.assertEqual(second.ended_at, start + timedelta(milliseconds=2500))


    def test_real_vad_regions_are_aggregated_without_duplicate_anchor(self) -> None:
        cfg = self.config()
        cfg.vad_min_rms = 100
        cfg.vad_min_speech_ms = 100
        cfg.vad_end_silence_ms = 200
        cfg.vad_pre_roll_ms = 100
        cfg.speaker_context_overlap_ms = 400
        cfg.speaker_context_max_gap_ms = 2000
        cfg.asr_min_chunk_seconds = 2.0
        cfg.asr_target_chunk_seconds = 5.0
        cfg.asr_max_chunk_seconds = 6.0
        cfg.asr_flush_idle_seconds = 1.0
        cfg.asr_short_flush_idle_seconds = 1.5
        vad = EnergyVADSegmenter(cfg)
        buf = ASRBuffer(cfg)
        start = datetime.now(timezone.utc)
        cursor = 0
        emitted = []
        def feed(amplitude: int, count: int) -> None:
            nonlocal cursor
            frame_pcm = array.array("h", [amplitude] * 320).tobytes()
            for _ in range(count):
                for seg in vad.feed(frame_pcm, start + timedelta(milliseconds=20 * cursor)):
                    emitted.extend(buf.add(seg, received_monotonic=cursor / 50.0))
                cursor += 1
        feed(1000, 100)  # 2.0 s parole
        feed(0, 35)      # clôture + petite pause
        feed(1000, 100)  # 2.0 s parole
        feed(0, 12)      # clôture
        if not emitted:
            chunk = buf.flush(reason="test", now_monotonic=cursor / 50.0)
            if chunk:
                emitted.append(chunk)
        self.assertEqual(len(emitted), 1)
        chunk = emitted[0]
        self.assertEqual(chunk.vad_region_count, 2)
        # Le contexte speaker VAD de 400 ms ne doit pas être dupliqué dans le fresh.
        self.assertLess(chunk.fresh_duration_ms, 5000)
        self.assertGreater(chunk.fresh_duration_ms, 4300)

    def test_max_is_never_exceeded_by_context(self) -> None:
        cfg = self.config()
        cfg.asr_target_chunk_seconds = 2.8
        cfg.asr_max_chunk_seconds = 3.0
        cfg.asr_context_overlap_ms = 800
        buf = ASRBuffer(cfg)
        start = datetime.now(timezone.utc)
        first = buf.add(region(start, 2800), received_monotonic=0.0)[0]
        self.assertEqual(first.input_duration_ms, 2800)
        second_start = start + timedelta(milliseconds=3000)
        second = buf.add(region(second_start, 2800), received_monotonic=0.2)[0]
        self.assertLessEqual(second.input_duration_ms, 3000)
        # Le gap n'est synthétisé que si un contexte précédent est effectivement
        # préfixé. Ici le fresh remplit presque toute la fenêtre : pas de contexte.
        self.assertEqual(second.context_bridge_ms, 0)
        self.assertEqual(second.leading_overlap_ms, 0)


class ASRBufferManagerTests(unittest.TestCase):
    def test_stream_close_flushes_pending_buffer(self) -> None:
        cfg = AudioConfig(
            asr_buffer_enabled=True,
            asr_min_chunk_seconds=8,
            asr_target_chunk_seconds=18,
            asr_max_chunk_seconds=30,
            asr_flush_idle_seconds=1.5,
            asr_short_flush_idle_seconds=4,
        )
        emitted = []
        manager = ASRBufferManager(cfg, lambda session_id, target, stream_id, chunk: emitted.append((session_id, stream_id, chunk)))
        start = datetime.now(timezone.utc)
        manager.add(3, object(), 42, region(start, 1000))
        self.assertEqual(emitted, [])
        self.assertTrue(manager.flush_stream(42))
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0][2].flush_reason, "stream-close")

    def test_disabled_mode_does_not_mutate_global_config(self) -> None:
        cfg = AudioConfig(asr_buffer_enabled=False, asr_context_overlap_ms=2500)
        emitted = []
        manager = ASRBufferManager(cfg, lambda session_id, target, stream_id, chunk: emitted.append(chunk))
        start = datetime.now(timezone.utc)
        manager.add(1, object(), 1, region(start, 1000, leading_overlap_ms=200))
        self.assertEqual(cfg.asr_context_overlap_ms, 2500)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0].leading_overlap_ms, 200)
        self.assertEqual(emitted[0].input_duration_ms, 1000)


if __name__ == "__main__":
    unittest.main()
