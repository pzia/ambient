from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ambient_transcriber.config import AppConfig
from ambient_transcriber.daemon import DaemonState, SessionCoordinator
from ambient_transcriber.storage import get_session, register_audio_stream
from ambient_transcriber.streams import CaptureTarget


class SessionCorrelationTests(unittest.TestCase):
    def target(self, key: str, direction: str) -> CaptureTarget:
        kind = "microphone" if direction == "input" else "system-monitor"
        return CaptureTarget(
            key=key,
            capture_source=key,
            endpoint_name=key,
            kind=kind,
            direction=direction,
            device_key="serial:SAME",
            device_label="Generic duplex device",
            default=False,
            reasons=("client-input" if direction == "input" else "client-output",),
            client_stream_ids=("1",),
            applications=("Meeting",),
            properties={},
        )

    def test_duplex_streams_attach_to_same_session_with_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            cfg.storage.database_path = Path(tmp) / "db.sqlite3"
            state = DaemonState()
            coord = SessionCoordinator(cfg, state)
            inp, out = self.target("input:dev", "input"), self.target("output:dev", "output")
            s1 = register_audio_stream(cfg.storage.database_path, stream_key="i1", endpoint_key=inp.key, device_key=inp.device_key, device_label=inp.device_label, direction=inp.direction, kind=inp.kind, node_name=inp.endpoint_name, reasons=inp.reasons, applications=inp.applications)
            s2 = register_audio_stream(cfg.storage.database_path, stream_key="o1", endpoint_key=out.key, device_key=out.device_key, device_label=out.device_label, direction=out.direction, kind=out.kind, node_name=out.endpoint_name, reasons=out.reasons, applications=out.applications)
            now = datetime.now(timezone.utc)
            session1 = coord.touch(inp, s1, now)
            session2 = coord.touch(out, s2, now)
            self.assertEqual(session1, session2)
            detail = get_session(cfg.storage.database_path, session1)
            self.assertEqual(len(detail["streams"]), 2)
            reasons = json.loads(detail["streams"][1]["correlation_reasons_json"])
            self.assertIn("same-physical-device", reasons)
            self.assertIn("paired-input-output", reasons)


if __name__ == "__main__":
    unittest.main()
