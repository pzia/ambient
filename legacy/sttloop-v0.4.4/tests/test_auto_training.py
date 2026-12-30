from __future__ import annotations

from pathlib import Path

import pytest

from sttloop.config import load_settings
from sttloop.db import db
import sttloop.training as training


def make_settings(tmp_path: Path, monkeypatch):
    ws = tmp_path / "ws"
    base = tmp_path / "base-model"
    root = tmp_path / "models"
    base.mkdir(parents=True)
    monkeypatch.setenv("STTLOOP_WORKSPACE", str(ws))
    monkeypatch.setenv("STTLOOP_AUDIO_ROOT", str(tmp_path / "audio"))
    monkeypatch.setenv("STTLOOP_TRAIN_BASE_MODEL", str(base))
    monkeypatch.setenv("STTLOOP_TRAIN_MODELS_ROOT", str(root))
    monkeypatch.setenv("STTLOOP_TRAIN_MIN_NEW_GOLD", "20")
    return load_settings()


def add_gold(settings, n: int):
    with db(settings.db_path) as con:
        row = con.execute("SELECT id FROM audio_files LIMIT 1").fetchone()
        if row is None:
            cur = con.execute(
                "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,local_done) VALUES(?,?,?,?,?,1)",
                ("/tmp/a.wav", "a.wav", 1, 1, "a" * 64),
            )
            file_id = cur.lastrowid
        else:
            file_id = row[0]
        start = con.execute("SELECT COALESCE(MAX(id),0) FROM segments").fetchone()[0]
        for i in range(n):
            x = float(start + i + 1)
            con.execute(
                """INSERT INTO segments(file_id,start,end,duration,local_text,review_status,human_text)
                   VALUES(?,?,?,?,?,'corrected',?)""",
                (file_id, x, x + 1.0, 1.0, f"local {x}", f"gold {x}"),
            )


def fake_export(settings, name, include_silver=True):
    out = settings.export_dir / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "lm_text.txt").write_text("bonjour\n", encoding="utf-8")
    return out, 1


def fake_adapt(export_dir: Path, source: Path, output: Path):
    (output / "am").mkdir(parents=True)
    (output / "conf").mkdir()
    (output / "graph").mkdir()
    (output / "graph" / "Gr.fst").write_bytes(b"fst")
    (output / "graph" / "words.txt").write_text("<eps> 0\n", encoding="utf-8")
    return output


def test_threshold_and_latest(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    monkeypatch.setattr(training, "export_kaldi", fake_export)
    monkeypatch.setattr(training, "adapt_vosk_lm", fake_adapt)
    monkeypatch.setattr(training, "_validate_vosk_model", lambda p: None)

    add_gold(s, 19)
    r = training.train_if_needed(s)
    assert not r.trained and r.new_gold == 19

    add_gold(s, 1)
    r = training.train_if_needed(s)
    assert r.trained
    assert r.latest is not None and r.latest.is_symlink()
    first = r.latest.resolve()
    assert first == r.model.resolve()

    add_gold(s, 19)
    r2 = training.train_if_needed(s)
    assert not r2.trained and r2.new_gold == 19

    add_gold(s, 1)
    r3 = training.train_if_needed(s)
    assert r3.trained
    assert r3.latest.resolve() == r3.model.resolve()
    assert r3.model.resolve() != first
    with db(s.db_path) as con:
        assert con.execute("SELECT count(*) FROM training_runs WHERE status='ok'").fetchone()[0] == 2


def test_failure_keeps_previous_latest(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    monkeypatch.setattr(training, "export_kaldi", fake_export)
    monkeypatch.setattr(training, "adapt_vosk_lm", fake_adapt)
    monkeypatch.setattr(training, "_validate_vosk_model", lambda p: None)
    add_gold(s, 20)
    good = training.train_if_needed(s)
    old_target = good.latest.resolve()

    add_gold(s, 20)
    def boom(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(training, "adapt_vosk_lm", boom)
    with pytest.raises(RuntimeError, match="boom"):
        training.train_if_needed(s)
    assert good.latest.resolve() == old_target
    with db(s.db_path) as con:
        assert con.execute("SELECT count(*) FROM training_runs WHERE status='error'").fetchone()[0] == 1
