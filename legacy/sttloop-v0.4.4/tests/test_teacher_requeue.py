from sttloop.config import load_settings
from sttloop.db import db
from sttloop.pipeline import requeue_retryable_teacher_errors


def _seed_segment(con, sid: int, error: str):
    con.execute(
        "INSERT INTO audio_files(id,path,relpath,size,mtime_ns,sha256,active,local_done) VALUES(?,?,?,?,?,?,1,1)",
        (sid, f"/tmp/{sid}.wav", f"{sid}.wav", 1, 1, f"sha{sid}"),
    )
    con.execute(
        "INSERT INTO segments(id,file_id,start,end,duration,local_text,local_score,teacher_error) VALUES(?,?,?,?,?,?,?,?)",
        (sid, sid, 0.0, 1.0, 1.0, "bonjour monde", 0.9, error),
    )


def test_requeue_only_retryable_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("STTLOOP_TEACHER_PROVIDER", "albert")
    s = load_settings(tmp_path / "work", tmp_path / "audio")
    with db(s.db_path) as con:
        _seed_segment(con, 1, "old 403")
        _seed_segment(con, 2, "empty response")
        _seed_segment(con, 3, "network")
        con.execute(
            "INSERT INTO teacher_requests(provider,model,segment_id,started_epoch,duration_s,status,http_status) VALUES(?,?,?,?,?,?,?)",
            (s.teacher_provider, s.teacher_model, 1, 1.0, 1.0, "error", 403),
        )
        con.execute(
            "INSERT INTO teacher_requests(provider,model,segment_id,started_epoch,duration_s,status,http_status) VALUES(?,?,?,?,?,?,?)",
            (s.teacher_provider, s.teacher_model, 2, 2.0, 1.0, "error", 200),
        )
        con.execute(
            "INSERT INTO teacher_requests(provider,model,segment_id,started_epoch,duration_s,status,http_status) VALUES(?,?,?,?,?,?,?)",
            (s.teacher_provider, s.teacher_model, 3, 3.0, 1.0, "network_error", None),
        )

    assert requeue_retryable_teacher_errors(s) == 2
    with db(s.db_path) as con:
        rows = {r["id"]: r["teacher_error"] for r in con.execute("SELECT id,teacher_error FROM segments")}
    assert rows[1] is None
    assert rows[3] is None
    assert rows[2] == "empty response"


def test_latest_request_controls_requeue(tmp_path, monkeypatch):
    monkeypatch.setenv("STTLOOP_TEACHER_PROVIDER", "albert")
    s = load_settings(tmp_path / "work", tmp_path / "audio")
    with db(s.db_path) as con:
        _seed_segment(con, 1, "current permanent error")
        con.execute(
            "INSERT INTO teacher_requests(provider,model,segment_id,started_epoch,duration_s,status,http_status) VALUES(?,?,?,?,?,?,?)",
            (s.teacher_provider, s.teacher_model, 1, 1.0, 1.0, "error", 403),
        )
        con.execute(
            "INSERT INTO teacher_requests(provider,model,segment_id,started_epoch,duration_s,status,http_status) VALUES(?,?,?,?,?,?,?)",
            (s.teacher_provider, s.teacher_model, 1, 2.0, 1.0, "error", 400),
        )
    assert requeue_retryable_teacher_errors(s) == 0
