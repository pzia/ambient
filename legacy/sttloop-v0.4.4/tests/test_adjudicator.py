from __future__ import annotations

from pathlib import Path

from sttloop.adjudicator import adjudicate_review
from sttloop.config import load_settings
from sttloop.db import db


def _seed(settings, *, disagreement=0.8):
    settings.audio_root.mkdir(parents=True, exist_ok=True)
    with db(settings.db_path) as con:
        cur = con.execute(
            "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active,local_done) VALUES(?,?,?,?,?,?,1,1)",
            (str(settings.audio_root / 'a.wav'), 'a.wav', 1, 1, 'abc', 10.0),
        )
        fid = cur.lastrowid
        cur = con.execute(
            """INSERT INTO segments(file_id,start,end,duration,local_text,teacher_text,teacher_provider,teacher_model,
               disagreement,review_batch,priority) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (fid, 0.0, 8.0, 8.0, 'le relais cas dix sept', 'le relais K dix sept', 'albert', 'whisper', disagreement, 1, 0.9),
        )
        return int(cur.lastrowid)


def test_adjudicator_stores_suggestion_without_creating_gold(tmp_path, monkeypatch):
    monkeypatch.setenv('STTLOOP_ADJUDICATOR_ENABLED', 'true')
    monkeypatch.setenv('ALBERT_API_KEY', 'test-key')
    settings = load_settings(tmp_path / 'work', tmp_path / 'audio')
    sid = _seed(settings)

    def fake_chat(**kwargs):
        return ({
            'suggested_text': 'le relais K17',
            'confidence': 0.9,
            'confidence_label': 'high',
            'reason': 'K est cohérent avec les deux hypothèses',
            'uncertain_tokens': [],
        }, {'choices': [{'message': {'content': '{}'}}]})

    monkeypatch.setattr('sttloop.adjudicator.adjudicate_chat', fake_chat)
    ok, failed, skipped, reason = adjudicate_review(settings, batch=1, count=1)
    assert (ok, failed, skipped, reason) == (1, 0, 0, None)
    with db(settings.db_path) as con:
        row = con.execute('SELECT * FROM segments WHERE id=?', (sid,)).fetchone()
        assert row['adjudicator_text'] == 'le relais K17'
        assert row['adjudicator_confidence_label'] == 'high'
        assert row['human_text'] is None
        assert row['review_status'] is None


def test_adjudicator_skips_low_disagreement(tmp_path, monkeypatch):
    monkeypatch.setenv('STTLOOP_ADJUDICATOR_ENABLED', 'true')
    monkeypatch.setenv('ALBERT_API_KEY', 'test-key')
    monkeypatch.setenv('STTLOOP_ADJUDICATOR_THRESHOLD', '0.2')
    settings = load_settings(tmp_path / 'work', tmp_path / 'audio')
    _seed(settings, disagreement=0.05)

    def should_not_call(**kwargs):
        raise AssertionError('LLM should not be called')

    monkeypatch.setattr('sttloop.adjudicator.adjudicate_chat', should_not_call)
    ok, failed, skipped, reason = adjudicate_review(settings, batch=1, count=1)
    assert ok == 0 and failed == 0 and skipped == 1 and reason is None
