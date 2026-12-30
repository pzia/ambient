from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ambient_transcriber.storage import (
    attach_stream_to_session,
    create_session,
    get_session,
    initialize_database,
    register_audio_stream,
)


class StreamStorageTests(unittest.TestCase):
    def test_stream_device_endpoint_and_session_association(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            self.assertEqual(initialize_database(db)["schema_version"], 25)
            session = create_session(db, origin="live_capture", started_at=datetime.now(timezone.utc).isoformat())
            stream = register_audio_stream(
                db,
                stream_key="input:mic:instance-1",
                endpoint_key="input:mic",
                device_key="serial:ABC",
                device_label="Generic USB Audio",
                direction="input",
                kind="microphone",
                node_name="mic",
                reasons=["client-input"],
                applications=["Meeting"],
                metadata={},
            )
            attach_stream_to_session(db, session_id=session, stream_id=stream, correlation_score=70, reasons=["same-physical-device"])
            detail = get_session(db, session)
            self.assertEqual(len(detail["streams"]), 1)
            self.assertEqual(detail["streams"][0]["device_key"], "serial:ABC")
            self.assertEqual(detail["streams"][0]["direction"], "input")


if __name__ == "__main__":
    unittest.main()
