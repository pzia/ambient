from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.diarization import (
    SherpaOnnxDiarizationBackend,
    apply_diarization_to_payload,
    diarization_backend_catalog,
    parse_sherpa_onnx_output,
)
from ambient_transcriber.storage import initialize_database
from ambient_transcriber.stt_backends import MossSTTBackend


class V117Tests(unittest.TestCase):
    def test_nested_diarization_and_moss_cpp_config(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                "[speech]\nbackend = \"local_moss\"\n\n"
                "[speech.local_moss]\nruntime = \"moss-transcribe.cpp\"\nbinary = \"/opt/moss-transcribe\"\nmodel_path = \"/models/moss.gguf\"\nthreads = 6\ndevice = \"cpu\"\n\n"
                "[speaker.diarization]\nbackend = \"sherpa_onnx\"\nrequired = true\n\n"
                "[speaker.diarization.sherpa_onnx]\nbinary = \"/opt/sherpa\"\nsegmentation_model = \"/models/seg.onnx\"\nembedding_model = \"/models/emb.onnx\"\nnum_clusters = 0\ncluster_threshold = 0.88\n",
                encoding="utf-8",
            )
            cfg = load_config(path)
        self.assertEqual(cfg.speech.local_moss.runtime, "moss-transcribe.cpp")
        self.assertEqual(cfg.speech.local_moss.threads, 6)
        self.assertEqual(cfg.speaker.diarization.backend, "sherpa_onnx")
        self.assertTrue(cfg.speaker.diarization.required)
        self.assertAlmostEqual(cfg.speaker.diarization.sherpa_onnx.cluster_threshold, 0.88)

    def test_parse_sherpa_output_ignores_chatter(self):
        rows = parse_sherpa_onnx_output(
            "OfflineSpeakerDiarizationConfig(...)\nStarted\n"
            "0.000 -- 1.250 speaker_00\n"
            "1.250 -- 2.500 speaker_01 confidence=0.875\n"
        )
        self.assertEqual(rows[0], {"start": 0.0, "end": 1.25, "speaker": "S01"})
        self.assertEqual(rows[1]["speaker"], "S02")
        self.assertAlmostEqual(rows[1]["confidence"], 0.875)

    def test_apply_diarization_splits_word_timestamped_segment(self):
        payload = {
            "text": "Bonjour monde encore",
            "segments": [{
                "id": 4,
                "start": 0.0,
                "end": 3.0,
                "text": "Bonjour monde encore",
                "speaker": None,
                "words": [
                    {"start": 0.0, "end": 0.8, "word": " Bonjour"},
                    {"start": 0.9, "end": 1.6, "word": " monde"},
                    {"start": 1.7, "end": 2.5, "word": " encore"},
                ],
            }],
        }
        diar = [
            {"start": 0.0, "end": 1.65, "speaker": "S01"},
            {"start": 1.65, "end": 3.0, "speaker": "S02"},
        ]
        out = apply_diarization_to_payload(payload, diar)
        self.assertEqual(len(out["segments"]), 2)
        self.assertEqual(out["segments"][0]["speaker"], "S01")
        self.assertEqual(out["segments"][0]["text"], "Bonjour monde")
        self.assertEqual(out["segments"][1]["speaker"], "S02")
        self.assertEqual(out["segments"][1]["text"], "encore")
        self.assertTrue(out["diarization"]["applied"])

    def test_native_speaker_label_is_preserved_as_prior_while_external_diarization_applies(self):
        payload = {"text": "Bonjour", "segments": [{"start": 0, "end": 1, "text": "Bonjour", "speaker": "S09"}]}
        out = apply_diarization_to_payload(payload, [{"start": 0, "end": 1, "speaker": "S01"}])
        self.assertEqual(out["segments"][0]["speaker"], "S09")
        self.assertEqual(out["segments"][0]["diarization_speaker"], "S01")
        self.assertEqual(out["diarization"]["source"], "sherpa_onnx")
        self.assertTrue(out["diarization"]["applied"])
        self.assertTrue(out["diarization"]["native_speaker_prior_preserved"])

    def test_external_diarization_can_split_one_native_speaker_segment_without_relabeling_identity(self):
        payload = {
            "text": "Bonjour monde encore",
            "segments": [{
                "start": 0.0, "end": 3.0, "text": "Bonjour monde encore", "speaker": "S09",
                "words": [
                    {"start": 0.0, "end": 0.8, "word": " Bonjour"},
                    {"start": 0.9, "end": 1.6, "word": " monde"},
                    {"start": 1.7, "end": 2.5, "word": " encore"},
                ],
            }],
        }
        diar = [
            {"start": 0.0, "end": 1.65, "speaker": "S01"},
            {"start": 1.65, "end": 3.0, "speaker": "S02"},
        ]
        out = apply_diarization_to_payload(payload, diar)
        self.assertEqual(len(out["segments"]), 2)
        self.assertEqual([x["speaker"] for x in out["segments"]], ["S09", "S09"])
        self.assertEqual([x["diarization_speaker"] for x in out["segments"]], ["S01", "S02"])

    def test_sherpa_backend_invokes_standalone_cli(self):
        cfg = AppConfig()
        cfg.speaker.diarization.backend = "sherpa_onnx"
        cfg.speaker.diarization.sherpa_onnx.num_clusters = 0
        cfg.speaker.diarization.sherpa_onnx.cluster_threshold = 0.9
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            binary = root / "sherpa"
            seg = root / "seg.onnx"
            emb = root / "emb.onnx"
            wav = root / "audio.wav"
            for p in (binary, seg, emb, wav):
                p.write_bytes(b"x")
            cfg.speaker.diarization.sherpa_onnx.binary = str(binary)
            cfg.speaker.diarization.sherpa_onnx.segmentation_model = str(seg)
            cfg.speaker.diarization.sherpa_onnx.embedding_model = str(emb)
            proc = subprocess.CompletedProcess([], 0, stdout="0.000 -- 1.000 speaker_00\n1.000 -- 2.000 speaker_01\n", stderr="progress 100%")
            with patch("ambient_transcriber.diarization.subprocess.run", return_value=proc) as run:
                backend = SherpaOnnxDiarizationBackend(cfg)
                self.assertTrue(backend.ready())
                rows = backend.diarize(wav)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[0], str(binary))
            self.assertIn(f"--segmentation.pyannote-model={seg}", cmd)
            self.assertIn(f"--embedding.model={emb}", cmd)
            self.assertIn("--clustering.cluster-threshold=0.9", cmd)
            self.assertEqual(rows[-1]["speaker"], "S02")

    def test_moss_cpp_runtime_invokes_binary_and_normalizes_json(self):
        cfg = AppConfig()
        cfg.speech.backend = "local_moss"
        cfg.speech.local_moss.runtime = "moss-transcribe.cpp"
        cfg.speech.local_moss.threads = 7
        cfg.speech.local_moss.device = "cpu"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            binary = root / "moss-transcribe"
            model = root / "moss-q5_k.gguf"
            wav = root / "audio.wav"
            for p in (binary, model, wav):
                p.write_bytes(b"x")
            cfg.speech.local_moss.binary = str(binary)
            cfg.speech.local_moss.model_path = str(model)
            stdout = json.dumps([
                {"start": 0.1, "end": 1.0, "speaker": "S01", "text": "Bonjour"},
                {"start": 1.1, "end": 2.0, "speaker": "S02", "text": "Salut"},
            ])
            proc = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
            with patch("ambient_transcriber.stt_backends.subprocess.run", return_value=proc) as run:
                backend = MossSTTBackend(cfg)
                self.assertTrue(backend.ready())
                result = backend.transcribe(wav, model="", language="fr", response_format="diarized_json")
            cmd = run.call_args.args[0]
            env = run.call_args.kwargs["env"]
            self.assertEqual(cmd[:4], [str(binary), "transcribe", str(model), str(wav)])
            self.assertIn("--format", cmd)
            self.assertIn("json", cmd)
            self.assertEqual(env["MTD_THREADS"], "7")
            self.assertEqual(env["MTD_DEVICE"], "cpu")
            self.assertEqual(result["text"], "Bonjour Salut")
            self.assertEqual(result["segments"][1]["speaker"], "S02")
            snap = backend.snapshot()
            self.assertEqual(snap["runtime"], "moss-transcribe.cpp")
            self.assertEqual(snap["kind"], "local_binary")

    def test_moss_auto_runtime_preserves_v116_server_when_no_gguf(self):
        cfg = AppConfig()
        cfg.speech.backend = "local_moss"
        cfg.speech.local_moss.runtime = "auto"
        cfg.speech.local_moss.model_path = ""
        backend = MossSTTBackend(cfg)
        self.assertFalse(backend._is_cpp())
        self.assertEqual(backend.snapshot()["runtime"], "sglang-omni")

    def test_api_110_exposes_diarization_catalog_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            cfg.audio.temp_root = Path(td) / "runtime"
            initialize_database(cfg.storage.database_path)
            app = ApiApplication(cfg)
            catalog = app.dispatch("GET", "/api/v1/diarization/backends")
            self.assertEqual(catalog.status, 200)
            self.assertEqual([x["id"] for x in catalog.body["items"]], ["off", "sherpa_onnx"])
            status = app.dispatch("GET", "/api/v1/diarization/status")
            self.assertEqual(status.body["backend"], "off")
            health = app.dispatch("GET", "/api/v1/health")
            self.assertEqual(health.body["api_version"], "1.29.0")
            self.assertIn("diarization_backend", health.body)
            spec = _openapi_spec()
            self.assertEqual(spec["info"]["version"], "1.29.0")
            self.assertIn("/api/v1/diarization/backends", spec["paths"])
            self.assertIn("/api/v1/diarization/status", spec["paths"])

    def test_diarization_catalog_declares_sherpa_capabilities(self):
        cfg = AppConfig()
        catalog = diarization_backend_catalog(cfg)
        items = {x["id"]: x for x in catalog["items"]}
        self.assertTrue(items["sherpa_onnx"]["capabilities"]["speaker_intervals"])
        self.assertFalse(items["sherpa_onnx"]["capabilities"]["confidence"])
        self.assertEqual(items["sherpa_onnx"]["runtime"], "sherpa-onnx")


if __name__ == "__main__":
    unittest.main()
