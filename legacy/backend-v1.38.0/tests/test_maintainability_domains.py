from __future__ import annotations

import ast
import unittest
from pathlib import Path

from ambient_transcriber.cli import build_parser
from ambient_transcriber.daemon import BatchWorker, CaptureManager, DaemonState, ProcessingWorker, SessionCoordinator
from ambient_transcriber.media import clip_wav_ms
from ambient_transcriber.speaker_vectors import Voiceprint


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "ambient_transcriber"


class MaintainabilityDomainTests(unittest.TestCase):
    def test_daemon_facade_reexports_domain_workers(self) -> None:
        self.assertEqual(DaemonState.__module__, "ambient_transcriber.daemon_state")
        self.assertEqual(SessionCoordinator.__module__, "ambient_transcriber.daemon_sessions")
        self.assertEqual(CaptureManager.__module__, "ambient_transcriber.daemon_capture")
        self.assertEqual(ProcessingWorker.__module__, "ambient_transcriber.daemon_processing")
        self.assertEqual(BatchWorker.__module__, "ambient_transcriber.daemon_batch")

    def test_speaker_neural_no_longer_imports_voiceprints(self) -> None:
        tree = ast.parse((SRC / "speaker_neural.py").read_text(encoding="utf-8"))
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertNotIn("voiceprints", modules)
        self.assertEqual(Voiceprint.__module__, "ambient_transcriber.speaker_vectors")

    def test_wav_clipping_is_centralized(self) -> None:
        self.assertTrue(callable(clip_wav_ms))
        offenders = []
        for name in ("batch.py", "reprocessing.py", "session_structure.py", "stt_comparison.py", "reference_benchmark.py"):
            text = (SRC / name).read_text(encoding="utf-8")
            if "def _clip_wav" in text:
                offenders.append(name)
        self.assertEqual(offenders, [])

    def test_cli_registry_preserves_public_command_names(self) -> None:
        parser = build_parser()
        actions = [a for a in parser._actions if hasattr(a, "choices") and isinstance(getattr(a, "choices", None), dict)]
        commands = set(actions[-1].choices)
        required = {
            "run", "api-serve", "sessions", "speaker-rematch-session", "batch-status",
            "batch-run-now", "batch-cancel", "stt-set", "capture-source-set", "ui-install",
        }
        self.assertTrue(required <= commands)


if __name__ == "__main__":
    unittest.main()
