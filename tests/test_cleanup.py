import json
import sqlite3
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from deploy import cleanup_legacy as tool


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "user"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for key in list(tool.os.environ):
        if key.startswith(("XDG_", "PHONE_BRIDGE_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(home / "run"))

    def reject(*args, **kwargs):
        pytest.fail("Commande réelle interdite")

    monkeypatch.setattr(tool.subprocess, "run", reject)
    return home


def put(p, data="test"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data)
    return p


def ambient(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.executescript("""
    PRAGMA journal_mode=WAL;
    create table sessions(id);
    create table segments(session_id,id,raw_text,final_text,refined_text);
    insert into segments values(4,1,'brut','corrigé','précis');
    """)
    con.close()
    return p


def make_loop(project):
    put(project / "sttloop/config.py")
    put(project / "sttloop/db.py")
    put(project / ".venv/bin/python")
    put(
        project / ".env",
        "STTLOOP_WORKSPACE=./sttloop-work\nSECRET=PRIVATE\nSTTLOOP_AUDIO_ROOT=./audio",
    )
    path = project / "sttloop-work/state.sqlite3"
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.executescript("""
    create table audio_files(id);
    create table segments(file_id,id,local_text,teacher_text,student_text,human_text,adjudicator_text,teacher_raw_json);
    insert into segments values(4,1,'local','prof','élève','humain','arbitre','PRIVATE');
    """)
    con.close()
    return path


def test_full(home, tmp_path, monkeypatch):
    base = home / ".local/share/ambient-transcriber"
    ambient(base / "hot/transcriber.sqlite3")
    ambient(base / "data/transcriber.sqlite3")
    put(base / "releases/1/ambient")
    (base / "current").symlink_to("releases/1")
    put(base / "retained-audio/test.wav", "PRIVATE")
    put(base / "transcripts/s1.md", "texte manuel")
    put(home / ".config/ambient-transcriber/secrets.env", "PRIVATE")
    put(home / ".local/bin/ambient-transcriber")
    put(home / "run/phone-bridge/state.json", '{"active":false}')
    put(home / ".config/phone-bridge/profiles.toml")
    put(home / ".local/share/phone-bridge/releases/v3/phone_bridge.py")
    put(home / ".local/bin/phone-bridge")
    app = home / ".local/share/ambient/hot/db"
    put(app)
    units = home / ".config/systemd/user"
    unit = put(
        units / "ambient-transcriber.service",
        "ExecStart=%h/.local/bin/ambient-transcriber run",
    )
    wanted = units / "default.target.wants" / unit.name
    wanted.parent.mkdir()
    wanted.symlink_to(unit)
    new_unit = put(units / "ambient-api.service")
    project = home / "Work/sttloop"
    make_loop(project)
    put(project / "sttloop-work/exports/v1/text", "utt-1 essai")
    original = put(project / "audio/original.wav")
    put(home / "Work/sttloop-models/refined/model.bin")
    put(home / ".cache/moss-transcribe/weights")
    hf = home / ".cache/huggingface/hub"
    put(hf / tool.HF_MODEL / "blobs/weights")
    other = put(hf / "another/blobs/weights")
    external = tmp_path / "disk"
    kept = put(external / "personal")
    put(external / "retained-audio/s1.wav")
    put(external / "sttloop-models/refined/v1/model")
    (external / "sttloop-models/refined/latest").symlink_to(kept)
    put(external / "moss/moss-transcribe-q5_k.gguf")
    unrelated = put(external / "moss/unrelated.gguf")
    calls = []

    def system(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(stdout="inactive")

    monkeypatch.setattr(tool.subprocess, "run", system)
    original_is_dir = Path.is_dir
    monkeypatch.setattr(
        Path, "is_dir", lambda p: str(p) == "/run/systemd/system" or original_is_dir(p)
    )
    options = dict(
        stores=[external / "retained-audio"],
        work=[external],
        moss=[external / "moss", hf / tool.HF_MODEL],
    )
    tool.cleanup(**options)
    assert not calls and unit.exists()
    tool.cleanup(home / "copy.zip", **options)
    assert not calls and original.exists() and base.exists()
    tool.cleanup(home / "final.zip", True, **options)
    assert not base.exists() and not wanted.is_symlink() and not unit.exists()
    assert not (home / ".config/phone-bridge").exists()
    assert not (home / "run/phone-bridge").exists()
    assert not (home / ".local/bin/phone-bridge").exists()
    assert not (project / ".env").exists() and not (project / ".venv").exists()
    assert not (home / "Work/sttloop-models").exists()
    assert not (external / "sttloop-models").exists()
    assert not (external / "retained-audio").exists()
    assert not (hf / tool.HF_MODEL).exists()
    assert not (external / "moss/moss-transcribe-q5_k.gguf").exists()
    assert all(p.exists() for p in (unrelated, other, kept, original, app, new_unit))
    assert len(calls) == 3 and calls[-1][-1] == "daemon-reload"
    with zipfile.ZipFile(home / "final.zip") as z:
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["count"] == 13
        texts = [z.read(n).decode() for n in z.namelist()]
        assert "humain" in texts and all("PRIVATE" not in t for t in texts)
        assert not z.testzip()
    assert (home / "final.zip.sha256").exists()


@pytest.mark.parametrize(
    "reason",
    [
        "corrupt_db",
        "damaged_zip",
        "changed_file",
        "new_file",
        "existing_zip",
        "nested_zip",
        "active_bridge",
        "symlink",
        "mount",
        "unknown_db",
    ],
)
def test_fail_closed(home, tmp_path, monkeypatch, reason):
    base = home / ".local/share/ambient-transcriber"
    db = ambient(base / "hot/transcriber.sqlite3")
    profile = put(home / ".config/phone-bridge/profiles.toml")
    out = home / "backup.zip"
    original = tool.export
    if reason == "corrupt_db":
        put(home / "Work/sttloop-work/state.sqlite3", "bad")
    if reason == "unknown_db":
        put(base / "other.db", "unknown")
    if reason == "active_bridge":
        put(home / "run/phone-bridge/state.json", '{"active":true}')
    if reason == "nested_zip":
        out = base / "data.zip"
    if reason == "existing_zip":
        put(out)
    if reason == "mount":
        monkeypatch.setattr(tool, "mounts", lambda: {base / "hot"})
    if reason == "symlink":
        (home / "sttloop-models").symlink_to(tmp_path)

    def export(path, entries):
        digest = original(path, entries)
        if reason == "damaged_zip":
            path.write_bytes(b"bad")
        if reason == "changed_file":
            profile.write_text("changed")
        if reason == "new_file":
            put(base / "new")
        return digest

    monkeypatch.setattr(tool, "export", export)
    with pytest.raises((ValueError, sqlite3.Error)):
        tool.cleanup(out, True)
    assert profile.exists() and db.exists()


def test_empty_and_idempotent(home):
    cmd = put(home / ".local/bin/phone-bridge")
    z = home / "archive.zip"
    with pytest.raises(ValueError):
        tool.cleanup(z, True)
    assert cmd.exists()
    tool.cleanup(z, True, allow_empty=True)
    assert not cmd.exists()
    tool.cleanup(z, True, allow_empty=True)
    assert z.exists()


def test_input_overlap(home):
    project = home / "sttloop"
    db = make_loop(project)
    put(project / ".env", "STTLOOP_AUDIO_ROOT=./sttloop-work/source")
    with pytest.raises(ValueError):
        tool.cleanup(home / "data.zip", True)
    assert db.exists()


def test_workspace(home, tmp_path):
    project = home / "sttloop"
    db = make_loop(project)
    custom = tmp_path / "custom"
    db.parent.rename(custom)
    env = put(project / ".env", f"STTLOOP_WORKSPACE={custom}")
    keep = put(custom / "notes")
    model = put(custom / "models/model")
    out = home / "archive.zip"
    with pytest.raises(ValueError, match="hors inventaire"):
        tool.cleanup(out, True)
    assert env.exists()
    tool.cleanup(out, True, workspaces=[custom])
    assert keep.exists() and not model.exists() and not (custom / db.name).exists()


def test_missing_disk(home):
    cfg = put(
        home / ".config/ambient-transcriber/config.toml",
        '[storage]\nhot_root="/missing/external/hot"',
    )
    with pytest.raises(ValueError, match="hors inventaire"):
        tool.cleanup(home / "test.zip", True, allow_empty=True)
    assert cfg.exists()


def test_command_directory(home):
    file = put(home / ".local/bin/phone-bridge/personal")
    with pytest.raises(ValueError, match="Fichier attendu"):
        tool.cleanup(home / "test.zip", True, allow_empty=True)
    assert file.exists()


def test_work_alias(home, tmp_path, capsys):
    disk = tmp_path / "external disk"
    model = put(disk / "sttloop-models/model")
    alias = home / "Work"
    alias.symlink_to(disk)
    project = home / "sttloop"
    make_loop(project)
    put(project / ".env", f'STTLOOP_TRAIN_MODELS_ROOT="{alias}/sttloop-models"')
    tool.cleanup()
    report = capsys.readouterr().out
    assert "--work" in report and "Cible " + str(disk) not in report
    out = home / "export.zip"
    with pytest.raises(ValueError, match="Lien Work"):
        tool.cleanup(out, True)
    assert model.exists() and not out.exists()
    with pytest.raises(ValueError, match="répertoire réel"):
        tool.cleanup(work=[alias])
    tool.cleanup(out, True, work=[disk])
    assert alias.is_symlink() and disk.exists() and not model.exists()


def test_broken_work_alias(home, capsys):
    (home / "Work").symlink_to(home / "missing")
    cmd = put(home / ".local/bin/sttloop")
    tool.cleanup()
    assert "Lien inaccessible" in capsys.readouterr().out
    with pytest.raises(ValueError, match="Lien Work"):
        tool.cleanup(home / "empty.zip", True, allow_empty=True)
    assert cmd.exists()


def test_external_layout(home, tmp_path, capsys):
    work = tmp_path / "Work"
    (home / "Work").symlink_to(work)
    albert = work / "albert-vosk-loop"
    db = make_loop(albert)
    db.parent.rename(work / "sttloop-data")
    put(albert / ".env", f"STTLOOP_WORKSPACE={home}/Work/sttloop-data")
    unrelated = put(work / "other/state.sqlite3")
    ambient(home / ".local/share/ambient-transcriber/hot/transcriber.sqlite3")
    audio = tmp_path / "AudioWork"
    weights = put(audio / "models/whisper/model.bin")
    voice = put(audio / "speaker-samples/a")
    attachment = put(audio / "attachments/b")
    other = put(audio / "models/other/model")
    ext = home / ".local/share/gnome-shell/extensions/ambient-transcriber@local"
    put(ext / "metadata.json", json.dumps({"uuid": ext.name}))
    cmd = put(home / ".local/bin/ambient-transcriber")
    alias = cmd.parent / "at-short"
    alias.symlink_to(cmd.name)
    rc = put(home / ".bash_aliases", "alias at-short=ambient-transcriber # secret123")
    drop = put(
        home / ".config/systemd/user/ambient-transcriber.service.d/override.conf"
    )
    z = home / "archive.zip"
    tool.cleanup(z, True, work=[work], audio_work=[audio], extension=True)
    report = capsys.readouterr().out
    assert "secret123" not in report and ".bash_aliases ligne 1" in report
    assert not alias.is_symlink() and not cmd.exists() and not drop.exists()
    assert not ext.exists() and not weights.exists() and not (albert / ".venv").exists()
    assert all(
        p.exists()
        for p in (unrelated, rc, other, voice, attachment, albert / "sttloop/db.py")
    )
    with zipfile.ZipFile(z) as archive:
        assert json.loads(archive.read("manifest.json"))["count"] == 8
    tool.cleanup(
        home / "second.zip",
        True,
        work=[work],
        audio_work=[audio],
        private=True,
        allow_empty=True,
    )
    assert not voice.exists() and not attachment.exists() and other.exists()


@pytest.mark.parametrize("include", [True, False])
def test_shared_audio(home, tmp_path, include, capsys):
    work = tmp_path / "Work"
    project = work / "albert-vosk-loop"
    make_loop(project)
    base = tmp_path / "AudioWork"
    shared = base / "retained-audio"
    track = put(shared / "recording.wav")
    put(project / ".env", f"STTLOOP_AUDIO_ROOT={shared}")
    model = put(base / "models/whisper/model.bin")
    opts = dict(work=[work], audio_work=[base], private=True, extension=True)
    tool.cleanup(**opts)
    assert "Cible exclue" in capsys.readouterr().out and track.exists()
    with pytest.raises(ValueError, match="shared-audio"):
        tool.cleanup(shared_audio=[base], **opts)
    z = home / "archive.zip"
    tool.cleanup(z, True, shared_audio=[shared] if include else [], **opts)
    assert track.exists() != include and not model.exists()
    with zipfile.ZipFile(z) as archive:
        assert json.loads(archive.read("manifest.json"))["count"] == 5

    if not include:
        assert (project / ".env").exists()
        tool.cleanup(home / "again.zip", True, allow_empty=True, **opts)
        assert track.exists()


@pytest.mark.parametrize("phase", ["export", "link", "erase", "replace"])
def test_resume_cleanup(home, monkeypatch, phase):
    db = ambient(home / ".local/share/ambient-transcriber/hot/transcriber.sqlite3")
    marker = put(home / ".config/phone-bridge/settings")
    out = home / "before.zip"

    def crash(*args, **kw):
        if phase == "export":
            args[0].write_bytes(b"partial")
        if phase in ("erase", "replace"):
            db.unlink()
        raise InterruptedError

    with monkeypatch.context() as m:
        if phase == "link":
            m.setattr(tool.os, "link", crash)
        else:
            m.setattr(tool, "export" if phase == "export" else "erase", crash)
        with pytest.raises(InterruptedError):
            tool.cleanup(out, True)
    if phase == "replace":
        marker.write_text("changed")
        with pytest.raises(ValueError):
            tool.cleanup(out, True)
        assert marker.exists()
        return
    tool.cleanup(out, True)
    tool.cleanup(out, True)
    assert not marker.exists() and not db.exists()
    with zipfile.ZipFile(out) as z:
        assert json.loads(z.read("manifest.json"))["count"] == 3
