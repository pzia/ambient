from __future__ import annotations

import math
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.audio import analyze_wav, choose_default_source, list_audio


class AudioTests(unittest.TestCase):
    def write_wav(self, path: Path, amplitude: int) -> None:
        rate = 16000
        samples = bytearray()
        for index in range(rate):
            value = int(amplitude * math.sin(2 * math.pi * 440 * index / rate))
            samples += int(value).to_bytes(2, "little", signed=True)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(samples)

    def test_analyze_non_silent_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.wav"
            self.write_wav(path, 4000)
            metrics = analyze_wav(path)
            self.assertAlmostEqual(metrics.duration_seconds, 1.0, places=2)
            self.assertEqual(metrics.sample_rate, 16000)
            self.assertFalse(metrics.likely_silent)
            self.assertGreater(metrics.rms, 1000)

    def test_analyze_silent_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "silence.wav"
            self.write_wav(path, 0)
            metrics = analyze_wav(path)
            self.assertTrue(metrics.likely_silent)
            self.assertEqual(metrics.peak, 0)

    def test_choose_monitor_for_default_sink(self) -> None:
        inventory = {
            "default_source": "mic",
            "default_sink": "sink-a",
            "sources": [
                {"name": "mic", "kind": "microphone", "default": True},
                {"name": "sink-a.monitor", "kind": "system-monitor", "default": False},
            ],
            "sinks": [{"name": "sink-a", "monitor_source": "sink-a.monitor"}],
        }
        self.assertEqual(choose_default_source("microphone", inventory), "mic")
        self.assertEqual(choose_default_source("system-monitor", inventory), "sink-a.monitor")

    @patch("ambient_transcriber.audio._default_name")
    @patch("ambient_transcriber.audio._pactl_json")
    def test_inventory_derives_monitor_name(self, pactl_json, default_name) -> None:
        default_name.side_effect = lambda kind: "mic" if kind == "source" else "sink-a"
        pactl_json.side_effect = lambda kind: (
            [
                {"index": 1, "name": "mic", "description": "Mic", "monitor_of_sink": 4294967295},
                {"index": 2, "name": "sink-a.monitor", "description": "Monitor", "monitor_of_sink": 7},
            ]
            if kind == "sources"
            else [{"index": 7, "name": "sink-a", "description": "Output"}]
        )
        inventory = list_audio()
        self.assertEqual(inventory["sinks"][0]["monitor_source"], "sink-a.monitor")


if __name__ == "__main__":
    unittest.main()
