from __future__ import annotations

import tempfile
import wave
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.api_domain import unassign_profile_from_session
from ambient_transcriber.attachments import add_attachment_bytes
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import (
    connection,
    create_session,
    create_session_audio_archive,
    create_speaker_profile,
    initialize_database,
    update_session_audio_archive,
    recover_incomplete_jobs,
    create_stt_comparison_job,
)
from ambient_transcriber.stt_comparison import compare_stt_models, configured_stt_targets


def _cfg(root: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.storage.database_path = root / "db.sqlite3"
    cfg.storage.retained_audio_path = root / "retained"
    cfg.audio.temp_root = root / "runtime"
    return cfg


def _wav(path: Path, seconds: float = 1.0, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\0\0" * int(seconds * rate))


def test_ccr020_eml_plain_html_and_binary_attachment_are_local_text():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); initialize_database(cfg.storage.database_path)
        sid = create_session(cfg.storage.database_path, origin="technical_probe", started_at="2026-09-03T10:00:00+00:00")
        eml = b"""From: =?utf-8?q?Andr=C3=A9?= <a@example.test>\r\nTo: b@example.test\r\nSubject: =?utf-8?q?R=C3=A9union?=\r\nDate: Wed, 03 Sep 2026 10:00:00 +0000\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=outer\r\n\r\n--outer\r\nContent-Type: multipart/alternative; boundary=alt\r\n\r\n--alt\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<html><style>x{}</style><script>alert(1)</script><body><p>Version HTML</p></body></html>\r\n--alt\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\nBonjour =C3=A0 tous.\r\n--alt--\r\n--outer\r\nContent-Type: application/octet-stream\r\nContent-Disposition: attachment; filename=secret.bin\r\nContent-Transfer-Encoding: base64\r\n\r\nAAECAwQ=\r\n--outer--\r\n"""
        item = add_attachment_bytes(cfg, sid, filename="message.eml", data=eml, mime_type="application/octet-stream")
        assert item["mime_type"] == "message/rfc822"
        assert item["extraction_status"] == "ready"
        with connection(cfg.storage.database_path) as con:
            row = con.execute("SELECT extracted_text FROM session_attachments WHERE id=?", (item["id"],)).fetchone()
        text = str(row[0])
        assert "Subject: Réunion" in text
        assert "Bonjour à tous." in text
        assert "Version HTML" not in text  # text/plain préféré dans multipart/alternative
        assert "secret.bin" in text
        assert "alert(1)" not in text
        assert "AAECAwQ" not in text

        html_only = b"""From: web@example.test
To: x@example.test
Subject: HTML only
MIME-Version: 1.0
Content-Type: text/html; charset=utf-8

<html><style>.x{display:none}</style><script>steal()</script><body><p>Bonjour <b>HTML</b></p></body></html>
"""
        item2 = add_attachment_bytes(cfg, sid, filename="html-only.eml", data=html_only)
        assert item2["extraction_status"] == "ready"
        with connection(cfg.storage.database_path) as con:
            text2 = str(con.execute("SELECT extracted_text FROM session_attachments WHERE id=?", (item2["id"],)).fetchone()[0])
        assert "Bonjour HTML" in text2
        assert "steal()" not in text2 and "display:none" not in text2


def test_ccr019_unassign_profile_from_whole_session_is_atomic_and_idempotent():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); db = cfg.storage.database_path; initialize_database(db)
        sid = create_session(db, origin="technical_probe", started_at="2026-09-03T10:00:00+00:00")
        other = create_session(db, origin="technical_probe", started_at="2026-09-03T11:00:00+00:00")
        profile = create_speaker_profile(db, display_name="Catherine", status="confirmed")
        with connection(db) as con:
            for cluster, sess in (("S1", sid), ("S4", sid), ("M2", sid), ("S9", other)):
                con.execute(
                    """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,
                         session_speaker,speaker_cluster,speaker_profile_id,speaker_confidence,speaker_match_method,revision,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (sess, 0, 1000, "microphone", "mic", "x", "x", cluster, cluster, profile, 1.0, "user-confirmed", 1, "2026-09-03T10:00:00+00:00"),
                )
                seg_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
                con.execute(
                    "INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,segment_id,session_id,raw_speaker,duration_seconds,matching_eligible) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (profile, b"x", "m", 1.0, "microphone", "2026-09-03T10:00:00+00:00", seg_id, sess, cluster, 1.0, 1),
                )
            # Ancienne référence de session sans segment encore attaché: le profil est
            # absent de toute la session, elle doit donc être désactivée elle aussi.
            con.execute(
                "INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,segment_id,session_id,raw_speaker,duration_seconds,matching_eligible) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (profile, b"legacy", "m", 1.0, "microphone", "2026-09-03T10:00:00+00:00", None, sid, "legacy", 1.0, 1),
            )
        result = unassign_profile_from_session(db, sid, profile)
        assert result["speaker_clusters"] == ["M2", "S1", "S4"]
        assert result["updated_segments"] == 3
        assert result["deactivated_embeddings"] == 4
        assert result["already_absent"] is False
        with connection(db) as con:
            assert con.execute("SELECT count(*) FROM segments WHERE session_id=? AND speaker_profile_id IS NULL", (sid,)).fetchone()[0] == 3
            assert con.execute("SELECT count(*) FROM segments WHERE session_id=? AND speaker_profile_id=?", (other, profile)).fetchone()[0] == 1
            assert con.execute("SELECT count(*) FROM speaker_match_rejections WHERE session_id=? AND speaker_profile_id=?", (sid, profile)).fetchone()[0] == 3
            assert con.execute("SELECT count(*) FROM speaker_embeddings WHERE session_id=? AND speaker_profile_id=? AND matching_eligible=1", (sid, profile)).fetchone()[0] == 0
            assert con.execute("SELECT count(*) FROM speaker_embeddings WHERE session_id=? AND speaker_profile_id=? AND matching_eligible=1", (other, profile)).fetchone()[0] == 1
            assert con.execute("SELECT count(*) FROM session_events WHERE session_id=? AND event_type='transcript_changed'", (sid,)).fetchone()[0] == 1
            assert con.execute("SELECT count(*) FROM session_events WHERE session_id=? AND event_type='speakers_changed'", (sid,)).fetchone()[0] == 1
        again = unassign_profile_from_session(db, sid, profile)
        assert again["already_absent"] is True and again["updated_segments"] == 0
        assert again["speaker_clusters"] == ["M2", "S1", "S4"]
        api = ApiApplication(cfg).dispatch("DELETE", f"/api/v1/sessions/{sid}/speaker-profile-assignments/{profile}")
        assert api.status == 200 and api.body["already_absent"] is True


class _FakeBackend:
    def __init__(self, cfg: AppConfig): self.cfg = cfg
    def ready(self): return True
    def snapshot(self): return {"ready": True}
    def engine_name(self): return f"fake:{self.cfg.speech.backend}:{self.cfg.speech.model or self.cfg.speech.local_whisper.model}"
    def transcribe(self, audio_path: Path, *, model: str, language: str, response_format: str):
        if self.cfg.speech.backend == "provider":
            return {"text": "bonjour à tous", "segments": [{"start": 0, "end": 1, "text": "bonjour à tous"}]}
        if self.cfg.speech.backend == "local_whisper":
            return {"text": "bonjour a tous", "segments": [{"start": 0, "end": 1, "text": "bonjour a tous"}]}
        return {"text": "bonjour tous", "segments": [{"start": 0, "end": 1, "text": "bonjour tous", "speaker": "S01"}]}


def test_stt_compare_all_configured_models_and_reference_metrics():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root)
        wav = root / "a.wav"; _wav(wav, 1.0)
        cfg.speech.backend = "local_whisper"
        cfg.speech.provider_model = "openai/whisper-large-v3"
        cfg.speech.local_whisper.model = "/models/large-v3-turbo"
        cfg.speech.local_moss.model_path = "/models/moss-q5.gguf"
        cfg.speech.models = {
            "albert": {"backend": "provider", "provider": "main", "model": "openai/whisper-large-v3"},
            "turbo": {"backend": "local_whisper", "model": "/models/large-v3-turbo"},
            "moss": {"backend": "local_moss", "model": "/models/moss-q5.gguf"},
        }
        targets = configured_stt_targets(cfg)
        assert {x["id"] for x in targets} == {"albert", "turbo", "moss"}
        assert [x["id"] for x in targets if x["active"]] == ["turbo"]
        with mock.patch("ambient_transcriber.stt_comparison.create_stt_backend", side_effect=lambda c: _FakeBackend(c)):
            result = compare_stt_models(cfg, wav, reference_text="bonjour à tous")
        assert result["completed_count"] == 3
        rows = {x["id"]: x for x in result["results"]}
        assert rows["albert"]["wer"] == 0
        assert rows["turbo"]["wer"] > 0  # accent perdu, token différent
        assert rows["moss"]["wer"] > rows["albert"]["wer"]
        assert len(result["pairwise"]) == 3


def test_stt_comparison_api_enqueues_retained_audio_job():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); db = cfg.storage.database_path; initialize_database(db)
        sid = create_session(db, origin="technical_probe", started_at="2026-09-03T10:00:00+00:00")
        wav = root / "retained.wav"; _wav(wav, 2.0)
        aid = create_session_audio_archive(db, session_id=sid, stream_id=None, source_kind="microphone", source_node="mic", audio_path=str(wav), started_at="2026-09-03T10:00:00+00:00")
        update_session_audio_archive(db, aid, ended_at="2026-09-03T10:00:02+00:00", duration_ms=2000, size_bytes=wav.stat().st_size, state="retained")
        app = ApiApplication(cfg)
        res = app.dispatch("POST", f"/api/v1/sessions/{sid}/stt-comparisons", body={"audio_archive_id": aid})
        assert res.status == 202 and res.body["state"] == "pending"
        job = app.dispatch("GET", f"/api/v1/stt-comparison-jobs/{res.body['id']}")
        assert job.status == 200 and job.body["request"]["audio_archive_id"] == aid

def test_stt_comparison_long_archive_requires_explicit_bounded_range():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); db = cfg.storage.database_path; initialize_database(db)
        sid = create_session(db, origin="technical_probe", started_at="2026-09-03T10:00:00+00:00")
        wav = root / "retained.wav"; _wav(wav, 1.0)
        aid = create_session_audio_archive(db, session_id=sid, stream_id=None, source_kind="microphone", source_node="mic", audio_path=str(wav), started_at="2026-09-03T10:00:00+00:00")
        update_session_audio_archive(db, aid, ended_at="2026-09-03T10:04:00+00:00", duration_ms=240000, size_bytes=wav.stat().st_size, state="retained")
        app = ApiApplication(cfg)
        too_long = app.dispatch("POST", f"/api/v1/sessions/{sid}/stt-comparisons", body={"audio_archive_id": aid})
        assert too_long.status == 400 and too_long.body["error"]["code"] == "comparison_range_required"
        bounded = app.dispatch("POST", f"/api/v1/sessions/{sid}/stt-comparisons", body={"audio_archive_id": aid, "range_start_ms": 0, "range_end_ms": 60000})
        assert bounded.status == 202


def test_recover_comparison_job_resets_business_state_to_pending():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); db = cfg.storage.database_path; initialize_database(db)
        sid = create_session(db, origin="technical_probe", started_at="2026-09-03T10:00:00+00:00")
        job = create_stt_comparison_job(db, job_id="cmp1", session_id=sid, request={"audio_archive_id": 1})
        with connection(db) as con:
            con.execute("UPDATE processing_jobs SET state='running' WHERE id=?", (job["processing_job_id"],))
            con.execute("UPDATE stt_comparison_jobs SET state='running' WHERE id='cmp1'")
        assert recover_incomplete_jobs(db) == 1
        with connection(db) as con:
            assert con.execute("SELECT state FROM processing_jobs WHERE id=?", (job["processing_job_id"],)).fetchone()[0] == "pending"
            assert con.execute("SELECT state FROM stt_comparison_jobs WHERE id='cmp1'").fetchone()[0] == "pending"


# unittest discover (utilisé par l'updater) ne collecte pas les fonctions pytest.
import unittest

class V120RegressionTests(unittest.TestCase):
    def test_eml_context(self):
        test_ccr020_eml_plain_html_and_binary_attachment_are_local_text()

    def test_profile_unidentify_all(self):
        test_ccr019_unassign_profile_from_whole_session_is_atomic_and_idempotent()

    def test_multi_model_comparison(self):
        test_stt_compare_all_configured_models_and_reference_metrics()

    def test_comparison_job_api(self):
        test_stt_comparison_api_enqueues_retained_audio_job()

    def test_comparison_range_guard(self):
        test_stt_comparison_long_archive_requires_explicit_bounded_range()

    def test_comparison_recovery(self):
        test_recover_comparison_job_resets_business_state_to_pending()
