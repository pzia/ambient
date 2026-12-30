from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ambient_transcriber.storage import (
    create_session,
    get_session,
    initialize_database,
    insert_transcription,
    mark_duplicate,
    reconcile_session_speakers,
    set_speaker_alias,
    speaker_clusters,
)


class SpeakerReconciliationTests(unittest.TestCase):
    def test_duplicate_audio_links_raw_chunk_speakers_to_same_session_cluster(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            initialize_database(db)
            started = datetime.now(timezone.utc)
            session = create_session(db, origin="live_capture", started_at=started.isoformat())
            first = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic-a",
                capture_started_at=started.isoformat(), stt_engine="speech", speaker_namespace="chunk_1",
                payload={"segments": [{"text": "Nous examinons le budget annuel.", "start": 0, "end": 2, "speaker": "SPEAKER_00"}]},
            )[0]
            second = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic-b",
                capture_started_at=(started + timedelta(milliseconds=40)).isoformat(), stt_engine="speech", speaker_namespace="chunk_2",
                payload={"segments": [{"text": "Nous examinons le budget annuel.", "start": 0, "end": 2, "speaker": "SPEAKER_00"}]},
            )[0]
            mark_duplicate(db, second, first)
            summary = reconcile_session_speakers(db, session)
            self.assertEqual(summary["merges"], 1)
            detail = get_session(db, session)
            by_id = {int(row["id"]): row for row in detail["segments"]}
            self.assertEqual(by_id[first]["speaker_cluster"], by_id[second]["speaker_cluster"])
            self.assertEqual(by_id[first]["speaker_display"], "S1")
            self.assertEqual(by_id[second]["speaker_cluster_reason"], "duplicate-audio")

    def test_anchor_segment_propagates_cluster_to_fresh_speech_in_same_new_chunk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            initialize_database(db)
            started = datetime.now(timezone.utc)
            session = create_session(db, origin="live_capture", started_at=started.isoformat())
            first = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic",
                capture_started_at=started.isoformat(), stt_engine="speech", speaker_namespace="chunk_1",
                payload={"segments": [{"text": "Je termine cette explication importante.", "start": 0, "end": 2, "speaker": "SPEAKER_00"}]},
            )[0]
            second = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic",
                capture_started_at=(started + timedelta(seconds=1.6)).isoformat(), stt_engine="speech", speaker_namespace="chunk_2",
                payload={"segments": [
                    {"text": "Je termine cette explication importante.", "start": 0, "end": 0.4, "speaker": "SPEAKER_00"},
                    {"text": "Et je continue après la pause.", "start": 1.0, "end": 2.5, "speaker": "SPEAKER_00"},
                ]},
            )
            mark_duplicate(db, second[0], first)
            reconcile_session_speakers(db, session)
            detail = get_session(db, session)
            by_id = {int(row["id"]): row for row in detail["segments"]}
            self.assertEqual(by_id[first]["speaker_cluster"], by_id[second[1]]["speaker_cluster"])

    def test_distinct_speakers_in_same_provider_chunk_are_never_merged_transitively(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            initialize_database(db)
            started = datetime.now(timezone.utc)
            session = create_session(db, origin="live_capture", started_at=started.isoformat())
            ids = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic",
                capture_started_at=started.isoformat(), stt_engine="speech", speaker_namespace="chunk_10",
                payload={"segments": [
                    {"text": "Première phrase suffisamment longue.", "start": 0, "end": 2, "speaker": "SPEAKER_00"},
                    {"text": "Deuxième phrase suffisamment longue.", "start": 2, "end": 4, "speaker": "SPEAKER_01"},
                ]},
            )
            bridge = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic2",
                capture_started_at=started.isoformat(), stt_engine="speech", speaker_namespace="chunk_11",
                payload={"segments": [
                    {"text": "Première phrase suffisamment longue.", "start": 0, "end": 2, "speaker": "SPEAKER_00"},
                    {"text": "Deuxième phrase suffisamment longue.", "start": 2, "end": 4, "speaker": "SPEAKER_00"},
                ]},
            )
            # Le même raw label chunk_11:SPEAKER_00 ne doit pas pouvoir réunir
            # SPEAKER_00 et SPEAKER_01 de chunk_10.
            mark_duplicate(db, bridge[0], ids[0])
            mark_duplicate(db, bridge[1], ids[1])
            summary = reconcile_session_speakers(db, session)
            self.assertGreaterEqual(summary["blocked_merges"], 1)
            detail = get_session(db, session)
            by_id = {int(row["id"]): row for row in detail["segments"]}
            self.assertNotEqual(by_id[ids[0]]["speaker_cluster"], by_id[ids[1]]["speaker_cluster"])

    def test_aliasing_raw_label_names_the_session_cluster(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            initialize_database(db)
            started = datetime.now(timezone.utc)
            session = create_session(db, origin="live_capture", started_at=started.isoformat())
            seg = insert_transcription(
                db, session_id=session, source_kind="microphone", source_node="mic",
                capture_started_at=started.isoformat(), stt_engine="speech", speaker_namespace="chunk_5",
                payload={"segments": [{"text": "Bonjour Alexandre.", "start": 0, "end": 1, "speaker": "SPEAKER_00"}]},
            )[0]
            reconcile_session_speakers(db, session)
            set_speaker_alias(db, session, "chunk_5:SPEAKER_00", "Alexandre")
            detail = get_session(db, session)
            self.assertEqual(detail["segments"][0]["speaker_display"], "Alexandre")
            self.assertEqual(speaker_clusters(db, session)[0]["display_name"], "Alexandre")


if __name__ == "__main__":
    unittest.main()
