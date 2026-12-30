from __future__ import annotations

import unittest

from ambient_transcriber.diarization import apply_diarization_to_payload


class V1352RegressionTests(unittest.TestCase):
    def test_vosk_bare_words_keep_spaces_after_diarization_split(self):
        payload = {
            "text": "donc on a encore plus dégradé que ça",
            "segments": [{
                "id": 0,
                "start": 0.0,
                "end": 4.0,
                "text": "donc on a encore plus dégradé que ça",
                "speaker": None,
                "words": [
                    {"start": 0.0, "end": 0.4, "word": "donc"},
                    {"start": 0.4, "end": 0.7, "word": "on"},
                    {"start": 0.7, "end": 0.9, "word": "a"},
                    {"start": 0.9, "end": 1.4, "word": "encore"},
                    {"start": 1.4, "end": 1.8, "word": "plus"},
                    {"start": 1.8, "end": 2.4, "word": "dégradé"},
                    {"start": 2.4, "end": 2.8, "word": "que"},
                    {"start": 2.8, "end": 3.1, "word": "ça"},
                ],
            }],
        }
        diarization = [
            {"start": 0.0, "end": 1.5, "speaker": "S01"},
            {"start": 1.5, "end": 4.0, "speaker": "S02"},
        ]
        out = apply_diarization_to_payload(payload, diarization)
        self.assertEqual(
            [row["text"] for row in out["segments"]],
            ["donc on a encore", "plus dégradé que ça"],
        )
        self.assertEqual(out["text"], "donc on a encore plus dégradé que ça")

    def test_whisper_leading_space_words_keep_existing_join_semantics(self):
        payload = {
            "text": "Bonjour monde !",
            "segments": [{
                "start": 0.0,
                "end": 2.0,
                "text": "Bonjour monde !",
                "speaker": None,
                "words": [
                    {"start": 0.0, "end": 0.6, "word": " Bonjour"},
                    {"start": 0.6, "end": 1.3, "word": " monde"},
                    {"start": 1.3, "end": 1.5, "word": " !"},
                ],
            }],
        }
        out = apply_diarization_to_payload(
            payload, [{"start": 0.0, "end": 2.0, "speaker": "S01"}]
        )
        self.assertEqual(out["segments"][0]["text"], "Bonjour monde !")


if __name__ == "__main__":
    unittest.main()
