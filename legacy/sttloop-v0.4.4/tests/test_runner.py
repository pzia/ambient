import time

from sttloop.config import load_settings
from sttloop import runner


def test_api_quota_does_not_abort_local_worker(tmp_path, monkeypatch):
    s = load_settings(tmp_path / "work", tmp_path / "audio")
    s.audio_root.mkdir(parents=True)
    local_finished = {"value": False}

    monkeypatch.setattr(runner, "scan", lambda settings: (0, 0))
    monkeypatch.setattr(runner, "_pending_teacher", lambda settings: 1)
    monkeypatch.setattr(runner, "_pending_local", lambda settings: 0 if local_finished["value"] else 1)

    def fake_local(settings, limit_files, stop_event, show_progress):
        time.sleep(0.08)
        local_finished["value"] = True
        return (3, 0)

    monkeypatch.setattr(runner, "analyze_local", fake_local)
    monkeypatch.setattr(runner, "teacher", lambda settings, count, stop_event=None: (0, 0, "quota journalier atteint"))

    result = runner.run_supervised(s, teacher_count=10, teacher_batch=2)
    assert local_finished["value"] is True
    assert result["local_ok"] == 3
    assert result["teacher_stop"] == "quota journalier atteint"
    assert result["stopped"] is False
