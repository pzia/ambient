from __future__ import annotations

import json
import unittest
from unittest import mock

from ambient_transcriber.config import AppConfig
from ambient_transcriber.providers import ProviderError
from ambient_transcriber.refinement import refine_session


def session_payload(n: int = 2):
    return {"segments": [
        {"id": i + 1, "final_text": f"texte {i+1}", "raw_text": f"texte {i+1}", "is_duplicate": 0, "session_speaker": None}
        for i in range(n)
    ]}


class RefinementTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_uses_json_schema_and_writes_only_validated_batch(self, get_session, provider_client, set_text) -> None:
        cfg = AppConfig(); cfg.refinement.model = "text-model"; cfg.refinement.batch_segments = 12
        get_session.return_value = session_payload(2)
        client = mock.Mock()
        client.chat_completion.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"segments": [{"id": 1, "text": "Texte 1."}, {"id": 2, "text": "Texte 2."}]})}}]}
        provider_client.return_value = client
        result = refine_session(cfg, 1)
        self.assertEqual(result["updated"], 2)
        response_format = client.chat_completion.call_args.kwargs["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertEqual(set_text.call_count, 2)

    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_invalid_large_json_is_split_and_retried(self, get_session, provider_client, set_text) -> None:
        cfg = AppConfig(); cfg.refinement.model = "text-model"; cfg.refinement.batch_segments = 12
        get_session.return_value = session_payload(2)
        client = mock.Mock()
        def answer(**kwargs):
            rows = json.loads(kwargs["messages"][1]["content"])["segments"]
            if len(rows) > 1:
                return {"choices": [{"finish_reason": "stop", "message": {"content": '{"segments":['}}]}
            row = rows[0]
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"segments": [{"id": row["id"], "text": row["text"] + "."}]})}}]}
        client.chat_completion.side_effect = answer
        provider_client.return_value = client
        result = refine_session(cfg, 1)
        self.assertEqual(result["updated"], 2)
        self.assertEqual(set_text.call_count, 2)
        self.assertGreaterEqual(client.chat_completion.call_count, 3)

    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_schema_unsupported_falls_back_to_json_object(self, get_session, provider_client, set_text) -> None:
        cfg = AppConfig(); cfg.refinement.model = "text-model"
        get_session.return_value = session_payload(1)
        client = mock.Mock()
        client.chat_completion.side_effect = [
            ProviderError("unsupported", kind="client", status_code=400),
            {"choices": [{"finish_reason": "stop", "message": {"content": '{"segments":[{"id":1,"text":"Texte 1."}]}'}}]},
        ]
        provider_client.return_value = client
        result = refine_session(cfg, 1)
        self.assertEqual(result["updated"], 1)
        calls = client.chat_completion.call_args_list
        self.assertEqual(calls[0].kwargs["response_format"]["type"], "json_schema")
        self.assertEqual(calls[1].kwargs["response_format"]["type"], "json_object")

class RefinementQuotaTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_already_current_session_uses_zero_provider_calls(self, get_session, provider_client) -> None:
        from ambient_transcriber.refinement import _source_hash
        cfg = AppConfig(); cfg.refinement.model = "text-model"
        segment = {"id": 1, "final_text": "bonjour", "raw_text": "bonjour", "is_duplicate": 0, "session_speaker": None, "refined_text": "Bonjour."}
        segment["refinement_hash"] = _source_hash(segment, "text-model")
        get_session.return_value = {"segments": [segment]}
        result = refine_session(cfg, 7)
        self.assertEqual(result["provider_calls"], 0)
        self.assertEqual(result["already_current"], 1)
        provider_client.assert_not_called()

    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_dynamic_batching_reduces_call_count(self, get_session, provider_client, set_text) -> None:
        cfg = AppConfig(); cfg.refinement.model = "text-model"; cfg.refinement.batch_segments = 48; cfg.refinement.batch_max_chars = 100000
        get_session.return_value = session_payload(100)
        client = mock.Mock()
        def answer(**kwargs):
            rows = json.loads(kwargs["messages"][1]["content"])["segments"]
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"segments": [{"id": r["id"], "text": r["text"] + "."} for r in rows]})}}]}
        client.chat_completion.side_effect = answer; provider_client.return_value = client
        result = refine_session(cfg, 3)
        self.assertEqual(result["updated"], 100)
        self.assertEqual(result["batches"], 3)
        self.assertEqual(result["provider_calls"], 3)

class RefinementAdaptiveSplitTests(unittest.TestCase):
    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_length_truncation_recursively_splits_until_success(self, get_session, provider_client, set_text) -> None:
        cfg = AppConfig()
        cfg.refinement.model = "text-model"
        cfg.refinement.batch_segments = 48
        cfg.refinement.batch_max_chars = 100000
        cfg.refinement.max_retry_calls = 2
        cfg.refinement.max_provider_calls_per_run = 24
        get_session.return_value = session_payload(4)
        client = mock.Mock()

        def answer(**kwargs):
            rows = json.loads(kwargs["messages"][1]["content"])["segments"]
            if len(rows) > 1:
                return {"choices": [{"finish_reason": "length", "message": {"content": '{"segments":['}}]}
            row = rows[0]
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"segments": [{"id": row["id"], "text": row["text"] + "."}]})}}]}

        client.chat_completion.side_effect = answer
        provider_client.return_value = client
        result = refine_session(cfg, 13)

        self.assertEqual(result["updated"], 4)
        self.assertEqual(result["provider_calls"], 7)
        self.assertEqual(result["retries"], 6)
        self.assertEqual(result["truncated_batches"], 3)
        self.assertEqual(result["adaptive_splits"], 3)
        self.assertEqual(result["max_split_depth"], 2)
        self.assertEqual(set_text.call_count, 4)

    @mock.patch("ambient_transcriber.refinement.set_refined_text")
    @mock.patch("ambient_transcriber.refinement.provider_client")
    @mock.patch("ambient_transcriber.refinement.get_session")
    def test_recursive_split_respects_retry_budget(self, get_session, provider_client, set_text) -> None:
        cfg = AppConfig()
        cfg.refinement.model = "text-model"
        cfg.refinement.max_retry_calls = 1
        cfg.refinement.max_provider_calls_per_run = 24
        get_session.return_value = session_payload(4)
        client = mock.Mock()
        client.chat_completion.return_value = {"choices": [{"finish_reason": "length", "message": {"content": ""}}]}
        provider_client.return_value = client

        # La profondeur configurée n'est plus une cause d'échec. Le provider
        # tronque même un segment unitaire, qui est le seul cas non subdivisible.
        with self.assertRaisesRegex(ValueError, "tronquée"):
            refine_session(cfg, 13)
        set_text.assert_not_called()
