from __future__ import annotations

import math
import tempfile
import unittest
import wave
from pathlib import Path

from ambient_transcriber.storage import (
    create_session, get_session, initialize_database, insert_transcription,
    list_speaker_profiles, reconcile_session_speakers,
)
from ambient_transcriber.api_domain import unassign_session_speaker_profile, assign_session_speaker_profile
from ambient_transcriber.voiceprints import cosine_similarity, extract_voiceprint, process_transcription_voiceprints


def tone(path: Path, f0: float, seconds: float = 3.0) -> None:
    rate = 16000
    data = bytearray()
    for i in range(int(rate * seconds)):
        sample = int(8000 * math.sin(2*math.pi*f0*i/rate) + 2500 * math.sin(2*math.pi*(f0*2.1)*i/rate))
        data += sample.to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(rate); wf.writeframes(data)


def tone_sequence(path: Path, tones: list[tuple[float, float]]) -> None:
    rate = 16000
    data = bytearray()
    phase_i = 0
    for f0, seconds in tones:
        for _ in range(int(rate * seconds)):
            sample = int(8000 * math.sin(2*math.pi*f0*phase_i/rate) + 2500 * math.sin(2*math.pi*(f0*2.1)*phase_i/rate))
            data += sample.to_bytes(2, "little", signed=True)
            phase_i += 1
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(rate); wf.writeframes(data)


class VoiceprintTests(unittest.TestCase):
    def test_similarity_separates_simple_acoustic_signatures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); a = root/"a.wav"; b = root/"b.wav"; c = root/"c.wav"
            tone(a, 120); tone(b, 120); tone(c, 220)
            va = extract_voiceprint(a); vb = extract_voiceprint(b); vc = extract_voiceprint(c)
            self.assertIsNotNone(va); self.assertIsNotNone(vb); self.assertIsNotNone(vc)
            self.assertGreater(cosine_similarity(va.vector, vb.vector), 0.99)
            self.assertLess(cosine_similarity(va.vector, vc.vector), 0.90)

    def test_profile_is_reused_across_sessions_for_strong_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/"db.sqlite3"; wav = root/"voice.wav"; tone(wav, 120)
            initialize_database(db)
            profile_ids = []
            for n in (1, 2):
                sid = create_session(db, origin="live_capture", started_at=f"2026-08-14T10:0{n}:00+02:00")
                payload = {"segments": [{"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Bonjour, ceci est un test suffisamment long."}]}
                ids = insert_transcription(db, session_id=sid, source_kind="microphone", source_node="mic", capture_started_at=f"2026-08-14T10:0{n}:00+02:00", payload=payload, stt_engine="whisper", speaker_namespace=f"chunk_{n}")
                reconcile_session_speakers(db, sid)
                stats = process_transcription_voiceprints(db, wav, session_id=sid, segment_ids=ids, payload=payload, source_kind="microphone")
                if n == 1:
                    self.assertEqual(stats["assigned"], 0)
                    assigned = assign_session_speaker_profile(db, sid, "S1", display_name="Reference")
                    profile_ids.append(assigned["speaker_profile_id"])
                else:
                    self.assertEqual(stats["assigned"], 1)
                    profile_ids.append(get_session(db, sid)["segments"][0]["speaker_profile_id"])
            self.assertEqual(profile_ids[0], profile_ids[1])
            self.assertEqual(len(list_speaker_profiles(db)), 1)


    def test_same_raw_stt_speaker_is_split_by_segment_acoustics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/"db.sqlite3"; wav = root/"sequence.wav"
            tone_sequence(wav, [(120, 3.0), (220, 3.0), (120, 3.0)])
            initialize_database(db)
            sid = create_session(db, origin="live_capture", started_at="2026-08-14T12:00:00+02:00")
            payload = {"segments": [
                {"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Première voix suffisamment longue."},
                {"start": 3.0, "end": 6.0, "speaker": "SPEAKER_00", "text": "Deuxième voix pourtant même label STT."},
                {"start": 6.0, "end": 9.0, "speaker": "SPEAKER_00", "text": "Retour de la première voix."},
            ]}
            ids = insert_transcription(
                db, session_id=sid, source_kind="microphone", source_node="mic",
                capture_started_at="2026-08-14T12:00:00+02:00", payload=payload,
                stt_engine="test", speaker_namespace="chunk_99",
            )
            reconcile_session_speakers(db, sid)
            self.assertEqual({x["speaker_cluster"] for x in get_session(db, sid)["segments"]}, {"S1"})
            stats = process_transcription_voiceprints(
                db, wav, session_id=sid, segment_ids=ids, payload=payload, source_kind="microphone"
            )
            rows = get_session(db, sid)["segments"]
            self.assertEqual([x["session_speaker"] for x in rows], ["chunk_99:SPEAKER_00"] * 3)
            self.assertEqual(rows[0]["speaker_cluster"], rows[2]["speaker_cluster"])
            self.assertNotEqual(rows[0]["speaker_cluster"], rows[1]["speaker_cluster"])
            self.assertEqual(rows[1]["speaker_cluster_reason"], "acoustic-session-split")
            self.assertGreaterEqual(stats["session_cluster_splits"], 1)
            self.assertGreaterEqual(stats["session_cluster_matches"], 1)


    def test_distinct_raw_labels_can_converge_acoustically_without_ghost_cluster(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/"db.sqlite3"; wav = root/"same-voice.wav"
            tone_sequence(wav, [(120, 3.0), (120, 3.0)])
            initialize_database(db)
            sid = create_session(db, origin="live_capture", started_at="2026-08-14T12:30:00+02:00")
            payload = {"segments": [
                {"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Même voix première partie."},
                {"start": 3.0, "end": 6.0, "speaker": "SPEAKER_01", "text": "Même voix deuxième partie."},
            ]}
            ids = insert_transcription(
                db, session_id=sid, source_kind="microphone", source_node="mic",
                capture_started_at="2026-08-14T12:30:00+02:00", payload=payload,
                stt_engine="test", speaker_namespace="chunk_101",
            )
            reconcile_session_speakers(db, sid)
            before = get_session(db, sid)
            self.assertEqual([x["speaker_cluster"] for x in before["segments"]], ["S1", "S2"])
            stats = process_transcription_voiceprints(
                db, wav, session_id=sid, segment_ids=ids, payload=payload, source_kind="microphone"
            )
            after = get_session(db, sid)
            self.assertEqual([x["speaker_cluster"] for x in after["segments"]], ["S1", "S1"])
            self.assertEqual([x["label"] for x in after["speaker_clusters"]], ["S1"])
            self.assertGreaterEqual(stats["session_cluster_matches"], 1)

    def test_human_profile_assignment_targets_acoustic_cluster_not_shared_raw_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/"db.sqlite3"; wav = root/"sequence.wav"
            tone_sequence(wav, [(120, 3.0), (220, 3.0)])
            initialize_database(db)
            sid = create_session(db, origin="live_capture", started_at="2026-08-14T13:00:00+02:00")
            payload = {"segments": [
                {"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Voix A suffisamment longue."},
                {"start": 3.0, "end": 6.0, "speaker": "SPEAKER_00", "text": "Voix B suffisamment longue."},
            ]}
            ids = insert_transcription(
                db, session_id=sid, source_kind="microphone", source_node="mic",
                capture_started_at="2026-08-14T13:00:00+02:00", payload=payload,
                stt_engine="test", speaker_namespace="chunk_100",
            )
            reconcile_session_speakers(db, sid)
            process_transcription_voiceprints(db, wav, session_id=sid, segment_ids=ids, payload=payload, source_kind="microphone")
            before = get_session(db, sid)["segments"]
            self.assertNotEqual(before[0]["speaker_cluster"], before[1]["speaker_cluster"])
            assigned = assign_session_speaker_profile(db, sid, before[0]["speaker_cluster"], display_name="Voix A")
            after = get_session(db, sid)["segments"]
            self.assertEqual(after[0]["speaker_profile_id"], assigned["speaker_profile_id"])
            self.assertIsNone(after[1]["speaker_profile_id"])

    def test_human_rejection_blocks_immediate_auto_rematch_even_before_cluster_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/"db.sqlite3"; wav = root/"voice.wav"; tone(wav, 120)
            initialize_database(db)

            # Première session : crée la référence globale de cette voix.
            sid1 = create_session(db, origin="live_capture", started_at="2026-08-14T10:01:00+02:00")
            payload1 = {"segments": [{"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Première référence vocale suffisamment longue."}]}
            ids1 = insert_transcription(db, session_id=sid1, source_kind="microphone", source_node="mic", capture_started_at="2026-08-14T10:01:00+02:00", payload=payload1, stt_engine="whisper", speaker_namespace="chunk_1")
            reconcile_session_speakers(db, sid1)
            process_transcription_voiceprints(db, wav, session_id=sid1, segment_ids=ids1, payload=payload1, source_kind="microphone")
            global_profile = assign_session_speaker_profile(db, sid1, "S1", display_name="Reference")["speaker_profile_id"]

            # Deuxième session : le matcher retrouve automatiquement ce profil.
            sid2 = create_session(db, origin="live_capture", started_at="2026-08-14T11:01:00+02:00")
            payload2 = {"segments": [{"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Deuxième occurrence vocale suffisamment longue."}]}
            ids2 = insert_transcription(db, session_id=sid2, source_kind="microphone", source_node="mic", capture_started_at="2026-08-14T11:01:00+02:00", payload=payload2, stt_engine="whisper", speaker_namespace="chunk_2")
            reconcile_session_speakers(db, sid2)
            process_transcription_voiceprints(db, wav, session_id=sid2, segment_ids=ids2, payload=payload2, source_kind="microphone")
            self.assertEqual(get_session(db, sid2)["segments"][0]["speaker_profile_id"], global_profile)

            # L'utilisateur dit explicitement : S1 n'est PAS ce profil.
            unassign_session_speaker_profile(db, sid2, "S1")

            # Nouveau chunk identique, encore sous un cluster provisoire différent S2.
            # La preuve acoustique négative doit empêcher la reproposition immédiate.
            payload3 = {"segments": [{"start": 0.0, "end": 3.0, "speaker": "SPEAKER_00", "text": "Troisième occurrence vocale suffisamment longue."}]}
            ids3 = insert_transcription(db, session_id=sid2, source_kind="microphone", source_node="mic", capture_started_at="2026-08-14T11:02:00+02:00", payload=payload3, stt_engine="whisper", speaker_namespace="chunk_3")
            reconcile_session_speakers(db, sid2)
            stats = process_transcription_voiceprints(db, wav, session_id=sid2, segment_ids=ids3, payload=payload3, source_kind="microphone")
            latest = get_session(db, sid2)["segments"][-1]
            self.assertNotEqual(latest["speaker_profile_id"], global_profile)
            self.assertGreaterEqual(stats["rejection_blocks"], 1)
