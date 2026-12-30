from __future__ import annotations

import unittest

from ambient_transcriber.audio import AudioSource


class AudioV1Tests(unittest.TestCase):
    def test_monitor_suffix_is_classified_as_system_monitor(self) -> None:
        source = AudioSource(
            index="1", name="bluez_output.AA_BB.1.monitor", description="Monitor of headset", state="RUNNING",
            sample_spec="s16le 1ch 16000Hz", channel_map="mono", monitor_of_sink=None, properties={}, default=False,
        )
        self.assertEqual(source.kind, "system-monitor")


if __name__ == "__main__":
    unittest.main()
