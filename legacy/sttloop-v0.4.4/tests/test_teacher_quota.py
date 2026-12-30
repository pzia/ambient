import time
from pathlib import Path

import pytest

from sttloop.config import load_settings
from sttloop.db import db
from sttloop.teacher_api import TeacherQuotaExceeded, quota_usage, reserve_request, finish_request


def test_albert_defaults_have_safety_margin(tmp_path, monkeypatch):
    monkeypatch.setenv("STTLOOP_TEACHER_PROVIDER", "albert")
    monkeypatch.delenv("STTLOOP_TEACHER_RPM", raising=False)
    monkeypatch.delenv("STTLOOP_TEACHER_RPD", raising=False)
    s = load_settings(tmp_path / "work", tmp_path / "audio")
    assert s.teacher_provider == "albert"
    assert s.teacher_rpm == 40
    assert s.teacher_rpd == 900
    assert s.teacher_model == "openai/whisper-large-v3"


def test_voxtral_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("STTLOOP_TEACHER_PROVIDER", "voxtral")
    monkeypatch.setenv("MISTRAL_API_KEY", "x")
    monkeypatch.delenv("STTLOOP_TEACHER_RPM", raising=False)
    monkeypatch.delenv("STTLOOP_TEACHER_RPD", raising=False)
    s = load_settings(tmp_path / "work", tmp_path / "audio")
    assert s.teacher_provider == "voxtral"
    assert s.teacher_api_key == "x"
    assert s.teacher_base_url == "https://api.mistral.ai/v1"
    assert s.teacher_model == "voxtral-mini-latest"
    assert s.teacher_rpm == 0 and s.teacher_rpd == 0


def test_persistent_daily_request_cap(tmp_path):
    db_path = tmp_path / "state.sqlite3"
    with db(db_path):
        pass
    rid = reserve_request(
        db_path,
        provider="albert",
        model="m",
        segment_id=1,
        duration_s=10,
        rpm_limit=0,
        rpd_limit=1,
        audio_minutes_limit=0,
    )
    finish_request(db_path, rid, status="ok", http_status=200)
    with pytest.raises(TeacherQuotaExceeded, match="quota journalier"):
        reserve_request(
            db_path,
            provider="albert",
            model="m",
            segment_id=2,
            duration_s=10,
            rpm_limit=0,
            rpd_limit=1,
            audio_minutes_limit=0,
        )
    usage = quota_usage(db_path, "albert", "m")
    assert usage.requests_today == 1
    assert usage.audio_minutes_today > 0


def test_persistent_audio_budget(tmp_path):
    db_path = tmp_path / "state.sqlite3"
    with db(db_path):
        pass
    reserve_request(
        db_path,
        provider="voxtral",
        model="v",
        segment_id=1,
        duration_s=50,
        rpm_limit=0,
        rpd_limit=0,
        audio_minutes_limit=1,
    )
    with pytest.raises(TeacherQuotaExceeded, match="budget audio"):
        reserve_request(
            db_path,
            provider="voxtral",
            model="v",
            segment_id=2,
            duration_s=20,
            rpm_limit=0,
            rpd_limit=0,
            audio_minutes_limit=1,
        )
