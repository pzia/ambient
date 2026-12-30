import os
import wave
from pathlib import Path

from sttloop.audio import ensure_clip
from sttloop.config import load_settings
from sttloop.corpus import archive_pending, archive_segment
from sttloop.db import db
from sttloop.exporter import export_kaldi
from sttloop.pipeline import scan


def make_wav(path: Path, seconds: float = 1.0, value: int = 0):
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(16000 * seconds)
    sample = int(value).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(sample * frames)


def make_settings(tmp_path: Path, monkeypatch):
    root = tmp_path / "source"
    ws = tmp_path / "work"
    corpus = tmp_path / "durable corpus"
    monkeypatch.setenv("STTLOOP_CORPUS_ROOT", str(corpus))
    return load_settings(ws, root)


def insert_segment(settings, file_id: int, teacher="bonjour le monde") -> int:
    with db(settings.db_path) as con:
        cur = con.execute(
            """INSERT INTO segments(file_id,start,end,duration,local_text,local_score,text_key,teacher_text)
               VALUES(?,?,?,?,?,?,?,?)""",
            (file_id, 0.1, 0.7, 0.6, "bonjour monde", 0.8, "bonjour monde", teacher),
        )
        return cur.lastrowid


def active_file_id(settings):
    with db(settings.db_path) as con:
        return con.execute("SELECT id FROM audio_files WHERE active=1").fetchone()[0]


def test_export_survives_source_deletion(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    source = s.audio_root / "nested" / "call.wav"
    make_wav(source, 1.0, 10)
    assert scan(s) == (1, 0)
    sid = insert_segment(s, active_file_id(s))
    clip = archive_segment(s, sid)
    assert clip.exists() and str(clip).startswith(str(s.corpus_root))

    source.unlink()
    scan(s)
    with db(s.db_path) as con:
        assert con.execute("SELECT active FROM audio_files").fetchone()[0] == 0

    out, n = export_kaldi(s, "after-delete")
    assert n == 1
    wav_scp = (out / "wav.scp").read_text()
    assert str(clip) in wav_scp
    assert "call.wav" not in wav_scp


def test_replaced_source_keeps_old_segment(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    source = s.audio_root / "same.wav"
    make_wav(source, 1.0, 0)
    scan(s)
    old_fid = active_file_id(s)
    sid = insert_segment(s, old_fid)
    clip = archive_segment(s, sid)

    make_wav(source, 1.2, 200)
    added, changed = scan(s)
    assert (added, changed) == (0, 1)
    with db(s.db_path) as con:
        files = con.execute("SELECT id,path,active FROM audio_files ORDER BY id").fetchall()
        assert len(files) == 2
        assert files[0]["active"] == 0 and "#sttloop-archived-" in files[0]["path"]
        assert files[1]["active"] == 1 and files[1]["path"] == str(source.resolve())
        seg = con.execute("SELECT file_id,clip_path FROM segments WHERE id=?", (sid,)).fetchone()
        assert seg["file_id"] == old_fid
        assert Path(seg["clip_path"]) == clip and clip.exists()


def test_legacy_cache_is_promoted(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    source = s.audio_root / "legacy.wav"
    make_wav(source, 1.0, 5)
    scan(s)
    sid = insert_segment(s, active_file_id(s), teacher=None)
    legacy = s.clip_cache / f"{sid}.wav"
    ensure_clip(source, 0.1, 0.6, legacy)
    assert legacy.exists()

    ok, failed = archive_pending(s)
    assert ok >= 1 and failed == 0
    with db(s.db_path) as con:
        row = con.execute("SELECT clip_path,clip_sha256 FROM segments WHERE id=?", (sid,)).fetchone()
    assert row["clip_path"] and Path(row["clip_path"]).exists()
    assert str(row["clip_path"]).startswith(str(s.corpus_root))
    assert row["clip_sha256"]

def test_upgrade_refuses_to_recreate_old_segment_from_replaced_source(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    source = s.audio_root / "unsafe.wav"
    make_wav(source, 1.0, 0)
    scan(s)
    old_fid = active_file_id(s)
    sid = insert_segment(s, old_fid)
    # Simulate 0.1.0: segment exists, but neither durable clip nor legacy cache exists.
    make_wav(source, 1.1, 123)
    import pytest
    with pytest.raises(RuntimeError, match="Aucun ancien segment n'a été reconstruit"):
        scan(s)
    with db(s.db_path) as con:
        seg = con.execute("SELECT clip_path FROM segments WHERE id=?", (sid,)).fetchone()
        assert seg["clip_path"] is None

def test_archive_repairs_deleted_durable_clip(tmp_path, monkeypatch):
    s = make_settings(tmp_path, monkeypatch)
    source = s.audio_root / "repair.wav"
    make_wav(source, 1.0, 7)
    scan(s)
    sid = insert_segment(s, active_file_id(s))
    clip = archive_segment(s, sid)
    clip.unlink()
    assert not clip.exists()
    ok, failed = archive_pending(s, only_available_sources=False, allow_source=True)
    assert ok >= 1 and failed == 0
    with db(s.db_path) as con:
        repaired = Path(con.execute("SELECT clip_path FROM segments WHERE id=?", (sid,)).fetchone()[0])
    assert repaired.exists()
