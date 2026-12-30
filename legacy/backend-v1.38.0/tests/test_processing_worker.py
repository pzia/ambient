from __future__ import annotations

import tempfile
import threading
import time
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from ambient_transcriber.config import AppConfig
from ambient_transcriber.daemon import DaemonState, ProcessingWorker
from ambient_transcriber.storage import create_session, enqueue_audio_job, get_session, initialize_database, insert_transcription, queue_stats


class ProcessingWorkerTests(unittest.TestCase):
    def test_worker_stores_transcript_and_deletes_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = AppConfig()
            cfg.storage.database_path = root / "db.sqlite3"
            cfg.audio.temp_root = root / "runtime"
            cfg.speech.model = "speech-model"
            initialize_database(cfg.storage.database_path)
            started = datetime.now(timezone.utc).isoformat()
            session = create_session(cfg.storage.database_path, origin="live_capture", started_at=started)
            wav_path = root / "runtime" / "spool" / "x.wav"
            wav_path.parent.mkdir(parents=True)
            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000); wav.writeframes(b"\0\0" * 1600)
            enqueue_audio_job(cfg.storage.database_path, session_id=session, payload={
                "audio_path": str(wav_path), "source_kind": "microphone", "source_node": "fake",
                "capture_started_at": started, "asr_input_duration_ms": 100,
                "asr_fresh_duration_ms": 100, "asr_vad_region_count": 1,
                "asr_buffer_wait_ms": 0, "asr_flush_reason": "test",
            })
            response = {"text": "Bonjour", "segments": [{"text": "Bonjour", "start": 0.0, "end": 0.1, "speaker": "SPEAKER_00"}]}
            provider = mock.Mock()
            provider.ready.return_value = True
            provider.snapshot.return_value = {"state": "closed"}
            provider.transcribe.return_value = response
            stop = threading.Event(); state = DaemonState(); worker = ProcessingWorker(cfg, stop, state, provider)
            worker.start()
            deadline = time.time() + 3
            while time.time() < deadline and queue_stats(cfg.storage.database_path).get("done", 0) < 1:
                time.sleep(0.05)
            stop.set(); worker.join(timeout=2)
            self.assertFalse(wav_path.exists())
            detail = get_session(cfg.storage.database_path, session)
            self.assertEqual(detail["segments"][0]["final_text"], "Bonjour")
            self.assertEqual(detail["segments"][0]["session_speaker"], "chunk_1:SPEAKER_00")
            runtime = state.snapshot()
            self.assertEqual(runtime["asr"]["completed_chunks"], 1)
            self.assertEqual(runtime["asr"]["last"]["input_duration_ms"], 100)
            self.assertTrue(any(event["event_type"] == "asr_chunk_transcribed" for event in detail["events"]))

    def test_same_stream_overlap_duplicate_is_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = AppConfig(); cfg.storage.database_path = root / "db.sqlite3"
            initialize_database(cfg.storage.database_path)
            start_dt = datetime.now(timezone.utc)
            session = create_session(cfg.storage.database_path, origin="live_capture", started_at=start_dt.isoformat())
            first_ids = insert_transcription(
                cfg.storage.database_path, session_id=session, source_kind="microphone", source_node="mic",
                capture_started_at=start_dt.isoformat(),
                payload={"segments": [{"text": "Nous examinons le budget annuel.", "start": 28.0, "end": 30.0, "speaker": "SPEAKER_00"}]},
                stt_engine="speech", speaker_namespace="chunk_1",
            )
            second_start = start_dt + timedelta(seconds=28)
            second_ids = insert_transcription(
                cfg.storage.database_path, session_id=session, source_kind="microphone", source_node="mic",
                capture_started_at=second_start.isoformat(),
                payload={"segments": [{"text": "Nous examinons le budget annuel.", "start": 0.0, "end": 2.0, "speaker": "SPEAKER_00"}]},
                stt_engine="speech", speaker_namespace="chunk_2",
            )
            worker = ProcessingWorker(cfg, threading.Event(), DaemonState(), mock.Mock())
            worker._deduplicate(session, second_ids, {"leading_overlap_ms": 2000})
            detail = get_session(cfg.storage.database_path, session)
            by_id = {int(row["id"]): row for row in detail["segments"]}
            self.assertEqual(by_id[second_ids[0]]["is_duplicate"], 1)
            self.assertEqual(by_id[second_ids[0]]["duplicate_of_segment_id"], first_ids[0])


if __name__ == "__main__":
    unittest.main()
