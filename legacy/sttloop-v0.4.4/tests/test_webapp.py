from fastapi.testclient import TestClient

from sttloop.config import load_settings
from sttloop.db import db
from sttloop.webapp import make_app


def test_review_home_renders_with_recent_starlette(tmp_path, monkeypatch):
    monkeypatch.setenv("STTLOOP_REVIEW_PORT", "8770")
    settings = load_settings(tmp_path / "work", tmp_path / "audio")
    client = TestClient(make_app(settings))
    response = client.get("/")
    assert response.status_code == 200
    assert "Validation humaine" in response.text
    assert settings.review_port == 8770


def test_review_page_shows_llm_suggestion(tmp_path, monkeypatch):
    settings = load_settings(tmp_path / 'work', tmp_path / 'audio')
    with db(settings.db_path) as con:
        fid = con.execute(
            "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active,local_done) VALUES(?,?,?,?,?,?,1,1)",
            ('/tmp/a.wav','a.wav',1,1,'abc',9.0),
        ).lastrowid
        con.execute(
            """INSERT INTO segments(file_id,start,end,duration,local_text,teacher_text,disagreement,review_batch,priority,
               adjudicator_text,adjudicator_confidence_label,adjudicator_reason,adjudicator_provider,adjudicator_model)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (fid,0,8,8,'texte local','texte prof',0.5,1,0.9,'texte proposé','high','raison','albert','openai/gpt-oss-120b'),
        )
    client = TestClient(make_app(settings))
    response = client.get('/')
    assert response.status_code == 200
    assert 'texte proposé' in response.text
    assert 'Utiliser suggestion' in response.text
    assert 'n\'entend pas l\'audio' in response.text


def test_review_page_is_compact_full_width_and_has_top_actions(tmp_path):
    settings = load_settings(tmp_path / "work", tmp_path / "audio")
    with db(settings.db_path) as con:
        fid = con.execute(
            "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active,local_done) VALUES(?,?,?,?,?,?,1,1)",
            ("/tmp/a.wav","a.wav",1,1,"ui",9.0),
        ).lastrowid
        con.execute(
            "INSERT INTO segments(file_id,start,end,duration,local_text,teacher_text,disagreement,review_batch,priority) VALUES(?,?,?,?,?,?,?,?,?)",
            (fid,0,8,8,"local","teacher",0.2,1,0.8),
        )
    client = TestClient(make_app(settings))
    response = client.get("/")
    assert response.status_code == 200
    assert 'class="actions top"' in response.text
    assert 'class="actions bottom"' in response.text
    assert response.text.count('value="validate"') == 2
    assert 'max-width:none' in response.text
    assert 'class="sources"' in response.text


def test_review_pending_rows_are_sorted_by_priority_desc_across_batches(tmp_path):
    settings = load_settings(tmp_path / "work", tmp_path / "audio")
    with db(settings.db_path) as con:
        fid = con.execute(
            "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active,local_done) VALUES(?,?,?,?,?,?,1,1)",
            ("/tmp/a.wav", "a.wav", 1, 1, "sort", 9.0),
        ).lastrowid
        ids = {}
        for idx, (label, priority, batch, status) in enumerate([
            ("low", 0.20, 9, None),
            ("high", 0.90, 1, None),
            ("mid", 0.50, 5, None),
            ("done", 0.99, 10, "skipped"),
        ]):
            start = float(idx * 10)
            ids[label] = con.execute(
                """INSERT INTO segments(file_id,start,end,duration,local_text,teacher_text,disagreement,review_batch,priority,review_status)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (fid, start, start + 8, 8, label, label, 0.2, batch, priority, status),
            ).lastrowid
    client = TestClient(make_app(settings))
    response = client.get("/")
    assert response.status_code == 200
    # Highest pending score is selected first, independently of review_batch.
    assert f"#{ids['high']} ·" in response.text
    list_start = response.text.index('aria-label="File de validation"')
    queue = response.text[list_start:]
    assert queue.index(f"#{ids['high']} ·") < queue.index(f"#{ids['mid']} ·") < queue.index(f"#{ids['low']} ·")
    assert queue.index(f"#{ids['low']} ·") < queue.index(f"#{ids['done']} ·")


def test_review_page_exposes_full_keyboard_workflow(tmp_path):
    settings = load_settings(tmp_path / "work", tmp_path / "audio")
    with db(settings.db_path) as con:
        fid = con.execute(
            "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active,local_done) VALUES(?,?,?,?,?,?,1,1)",
            ("/tmp/a.wav", "a.wav", 1, 1, "keys", 9.0),
        ).lastrowid
        con.execute(
            """INSERT INTO segments(file_id,start,end,duration,local_text,teacher_text,student_text,disagreement,student_disagreement,
               review_batch,priority,adjudicator_text)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (fid, 0, 8, 8, "local", "teacher", "student", 0.2, 0.3, 1, 0.8, "llm"),
        )
    client = TestClient(make_app(settings))
    response = client.get("/")
    assert response.status_code == 200
    for fragment in [
        "Espace", "±2 s", "Échap", "Ctrl/⌘+Entrée",
        'id="validateButton"', 'id="skipButton"', 'id="badAudioButton"',
        'id="useTeacher"', 'id="useLocal"', 'id="useStudent"', 'id="useLlm"',
        "navigateReview('next')", "navigateReview('prev')", "toggleAudio()", "seekAudio(-2)",
    ]:
        assert fragment in response.text
