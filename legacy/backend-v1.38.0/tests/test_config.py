from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ambient_transcriber.config import load_config


class ConfigTests(unittest.TestCase):
    def test_provider_and_speech_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[providers.main]\nbase_url="https://example.test"\napi_key_env="TEST_KEY"\n[speech]\nlanguage="en"\nmodel="speech-model"\n[audio]\nsample_rate=8000\n', encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.provider("main").base_url, "https://example.test")
            self.assertEqual(config.speech.language, "en")
            self.assertEqual(config.speech.model, "speech-model")
            self.assertEqual(config.audio.sample_rate, 8000)


if __name__ == "__main__":
    unittest.main()
