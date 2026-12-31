import asyncio
import hashlib
import io
import json
import sqlite3
import tarfile
import zipfile

import pytest
from fastapi.testclient import TestClient

from ambient import access, agent, api, archive, audio, core, jobs, store, update
from deploy import cleanup_legacy as legacy


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def test_rest():
    c = client()
    p = "/api/v1/sessions"
    assert c.get(p, headers={"Origin": "http://example.org"}).status_code == 403
    assert c.get(p, headers={"Authorization": "bad"}).status_code == 401
    assert c.post(p).json() == 1
    op = dict(
        oid="1", base=0, pos=0, before="", insert="é🙂\n! À revoir #suivi.des-actions"
    )
    for _ in range(2):
        assert c.post(p + "/1/operations", json=op).json() == 1
    op.update(oid="2", pos=2, base=1, insert="e")
    assert c.post(p + "/1/operations", json=op).json() == 2
    assert c.post(p + "/1/operations", json={**op, "oid": "3"}).status_code == 409
    s = c.get(p + "/1").json()
    assert s["body"].startswith("é🙂e") and len(s["annotations"]) == 1
    assert s["tags"] == [[2, "#suivi.des-actions"]]
    assert c.get(p + "?q=revoir").json()[0]["id"] == 1


def test_transcript():
    original = "@Amelie : Et il faut décider maintenant Super projet. Oui mais quelles actions ?"
    edited = "@nathalie : Et il faut décider maintenant SUPERPRO.\n@amelie: Oui mais quelles actions ?"
    with store.db(True) as d:
        sid = core.create(d)
        for i, t in enumerate([original, "\nSuite"]):
            core.change(
                d,
                sid,
                core.Edit(
                    oid=str(i),
                    base=i,
                    pos=0 if not i else len(original),
                    before="",
                    insert=t,
                ),
                "append",
            )
        core.change(
            d, sid, core.Edit(oid="h", base=1, pos=0, before=original, insert=edited)
        )
    store.init()
    with store.db() as d:
        body = core.session(d, sid)["body"]
        assert body == edited + "\nSuite"
        assert [s[2] for s in core.parse(body)["speakers"]] == ["nathalie", "amelie"]


def test_tracks_retention():
    pcm = b"\x00\x01" * 16000
    sid = audio.save(pcm, "mic", 1)
    assert audio.save(pcm, "monitor", 1) == sid
    assert audio.save(pcm, "mic", 302) != sid
    with store.db(True) as d:
        assert d.execute("select count(*) from jobs").fetchone()[0] == 2
        d.execute("update jobs set state='completed'")
        d.execute("update assets set done=1")
        d.execute("update sessions set pin=1 where id=?", (sid,))
    archive.maintain()
    with store.db() as d:
        assert [
            a[0] for a in d.execute("select volume from assets order by start")
        ] == ["", "", "purged"]


def test_job(monkeypatch):
    sid = audio.save(b"\x00\x01" * 16000, "mic", 1)
    monkeypatch.setattr(jobs, "available", lambda *a: True)
    monkeypatch.setattr(jobs, "infer", lambda *a: ("texte", []))
    assert jobs.step() and not jobs.step()
    with store.db() as d:
        assert core.session(d, sid)["body"] == "texte"
    monkeypatch.setattr(
        jobs.psutil,
        "sensors_battery",
        lambda: type("Battery", (), {"power_plugged": False}),
    )
    assert not jobs.heavy()


def test_mcp():
    tools = asyncio.run(agent.server("fixture").list_tools())
    assert {"get_transcript", "get_passage", "list_sessions"} <= {t.name for t in tools}
    assert all(t.name.startswith(("list_", "get_", "search_")) for t in tools)


def test_update(tmp_path, monkeypatch):
    p = tmp_path / "archive"
    with tarfile.open(p, "w") as t:
        t.addfile(tarfile.TarInfo("../outside"), io.BytesIO())
    for digest in ("bad", "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()):
        with pytest.raises(ValueError):
            update.unpack(p, digest, tmp_path)
    old = tmp_path / "old"
    old.mkdir()
    update.switch(old)
    monkeypatch.setattr(update, "system", lambda *a: None)
    with pytest.raises(ZeroDivisionError):
        update.activate(tmp_path, lambda: 1 / 0)
    assert (store.root() / "current").resolve() == old


def test_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(
        legacy.subprocess,
        "run",
        lambda *a, **kw: type("Unit", (), {"stdout": "not-found"}),
    )
    path = tmp_path / "data/ambient-transcriber/hot/transcriber.sqlite3"
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as d:
        d.executescript(
            "pragma journal_mode=wal; create table sessions(id);create table segments(session_id,id,raw_text,final_text,refined_text);insert into segments values(1,2,'brut','corrigé',null);"
        )
    d.close()
    z = tmp_path / "out.zip"
    with pytest.raises(ValueError):
        legacy.cleanup(path.parent / "bad", True)
    assert path.exists()
    legacy.cleanup(z, True)
    assert not path.exists()
    with zipfile.ZipFile(z) as f:
        assert json.loads(f.read("manifest.json"))["count"] == 2
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(z)
    with pytest.raises(ValueError):
        legacy.cleanup(tmp_path / "no", True)
    assert z.exists()


def test_improvement_respects_typing():
    with store.db(True) as d:
        sid = core.create(d)
        core.reconcile(d, sid, "a", "partial", "Bonjour")
        core.reconcile(d, sid, "a", "tiny", "Bonjour tout le monde")
        core.change(
            d,
            sid,
            core.Edit(oid="user", base=2, pos=0, before="Bonjour", insert="! Bonsoir"),
        )
        core.reconcile(d, sid, "a", "nano", "Bonjour.")
        core.reconcile(d, sid, "a", "2b", "Salut")
        assert core.session(d, sid)["body"] == "! Bonsoir tout le monde"


def test_provider(monkeypatch):
    from ambient import providers

    c = client()
    config = dict(
        provider="https://example.org/v1/", allow_summary=True, summary_model="test"
    )
    assert (
        c.put("/api/v1/settings", json=config).json()["provider"]
        == "https://example.org/v1"
    )
    assert c.post("/api/v1/provider-key", content="secret-example").json()
    assert "secret-example" not in c.get("/api/v1/settings").text
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d, sid, core.Edit(oid="u", base=0, pos=0, before="", insert="Exemple")
        )
    monkeypatch.setattr(providers, "request", lambda *a: "résumé")
    providers.step()
    assert c.get("/api/v1/sessions/1/documents").json()[0]["value"] == "résumé"
    assert c.post("/api/v1/sessions/1/stt/x").status_code == 403


def test_volume(tmp_path, monkeypatch):
    usb = tmp_path / "usb"
    usb.mkdir()
    sid = audio.save(b"\x00\x01" * 16000, "mic", 1)
    with store.db(True) as d:
        d.execute("update config set value=?", ('{"volume":"ABC"}',))
        d.execute("update assets set done=unixepoch()")
        d.execute("update jobs set state='completed'")
        a = d.execute("select * from assets where sid=?", (sid,)).fetchone()
    monkeypatch.setattr(archive, "volumes", lambda: {})
    archive.maintain()
    local = archive.location(a)
    assert local.is_file()
    monkeypatch.setattr(archive, "volumes", lambda: {"ABC": usb})
    archive.maintain()
    assert not local.exists()
    assert hashlib.sha256(next(usb.rglob("*.wav")).read_bytes()).hexdigest() == a["sha"]


def test_profile_and_anchor():
    with store.db(True) as d:
        sid = core.create(d)
        core.reconcile(d, sid, "a", "tiny", "@Élise : test")
        assert core.transcript(d, sid)["profiles"] == {"élise": None}
        assert core.confirm(d, sid, "élise") == core.confirm(d, sid, "élise")
        core.change(
            d, sid, core.Edit(oid="add", base=1, pos=0, before="", insert="!note\n")
        )
        assert core.anchors(d, sid)["a"] == [6, 19]


@pytest.mark.parametrize("outcome", ["result", "failure", "yield"])
def test_cancel_worker_wins_race(monkeypatch, outcome):
    sid = audio.save(b"\x00\x01" * 16000, "mic", 1)

    def worker(j, _threads):
        with store.db(True) as d:
            assert core.control_job(d, j["id"], "cancel") == "cancelling"
            with pytest.raises(core.Conflict):
                core.control_job(d, j["id"], "retry")
        if outcome == "failure":
            raise OSError
        if outcome == "yield":
            return None
        return "late result", [{"text": "late"}]

    monkeypatch.setattr(jobs, "available", lambda *args: True)
    monkeypatch.setattr(jobs, "infer", worker)
    assert jobs.step()
    assert not jobs.step()
    with store.db() as d:
        assert core.session(d, sid)["rev"] == 0
        assert tuple(
            d.execute("select state,result,events,tries from jobs").fetchone()
        ) == ("cancelled", None, None, 0)
        assert d.execute("select done from assets").fetchone()[0] is None


def test_jobs_rest_and_recovery():
    c = client()
    sid = audio.save(b"\x00\x01" * 16000, "mic", 1)
    (row,) = c.get(f"/api/v1/sessions/{sid}/raw").json()
    path = f"/api/v1/jobs/{row['id']}/"
    assert c.post(path + "cancel").json() == "cancelled"
    assert c.post(path + "retry").json() == "pending"
    with store.db(True) as d:
        d.execute("update jobs set state='running'")
    assert c.post(path + "cancel").json() == "cancelling"
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert c.get(f"/api/v1/sessions/{sid}/raw").json()[0]["state"] == "cancelled"
    assert c.post(path + "retry").json() == "pending"
    with store.db(True) as d:
        d.execute("update jobs set state='completed'")
    assert c.post(path + "retry").status_code == 409
    assert c.post(path + "cancel").status_code == 409


def test_mcp_rest_scope():
    c = client()
    sid = c.post("/api/v1/sessions").json()
    c.headers["Authorization"] = "Bearer " + access.reader_token()
    for uri in (
        "status",
        "sessions",
        f"sessions/{sid}",
        f"sessions/{sid}/raw",
        f"sessions/{sid}/documents",
    ):
        assert c.get("/api/v1/" + uri).status_code == 200
    for uri in ("settings", "devices", "audio/x", f"sessions/{sid}/events"):
        assert c.get("/api/v1/" + uri).status_code == 403
    for uri in (
        "sessions",
        "provider-key",
        "jobs/1/cancel",
        f"sessions/{sid}/operations",
    ):
        assert c.post("/api/v1/" + uri).status_code == 403
    assert c.put("/api/v1/settings", json={"record": True}).status_code == 403
    assert not client().get("/api/v1/settings").json()["record"]


def test_activity_preemption_and_resume(monkeypatch):
    with store.db(True) as d:
        d.execute("""update config set value='{"profiles":["nano"]}'""")
    sid = audio.save(bytes(32000), "mic", 1)
    monkeypatch.setattr(jobs, "available", lambda *args: True)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    samples = iter(
        [
            "invalid",
            "(uint64 14999,)",
            "(uint64 15000,)",
            "(uint64 2,)",
            "(uint64 18000,)",
        ]
    )
    monkeypatch.setattr(jobs.sp, "check_output", lambda *a, **k: next(samples))
    assert not jobs.step()
    assert not jobs.step()

    def preempt(j, threads):
        assert jobs.should_yield(j)
        return None

    monkeypatch.setattr(jobs, "infer", preempt)
    assert jobs.step()
    with store.db() as d:
        assert tuple(d.execute("select id,state,tries from jobs").fetchone()) == (
            1,
            "pending",
            0,
        )
        assert not core.session(d, sid)["body"]
    monkeypatch.setattr(jobs, "infer", lambda *args: ("repris", [{"text": "repris"}]))
    assert jobs.step()
    with store.db() as d:
        assert core.session(d, sid)["body"] == "repris"
    monkeypatch.setattr(jobs, "heavy", lambda: False)
    assert jobs.admission(0) == "POWER_OR_LOAD"


def test_idle_probe_timeout(monkeypatch):
    monkeypatch.setattr(jobs, "heavy", lambda: True)

    def timeout(*args, **kwargs):
        raise jobs.sp.TimeoutExpired("gdbus", 0.8)

    monkeypatch.setattr(jobs.sp, "check_output", timeout)
    assert jobs.admission(15) == "IDLE_UNAVAILABLE"
    assert jobs.admission(0) == "OK"


def test_chunked(monkeypatch):
    monkeypatch.setattr(audio, "MAX_INPUT", 12)
    monkeypatch.setattr(audio, "decode_bounded", lambda stream: len(stream.read()))

    def chunks(size):
        yield b'--part\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'
        yield b"a" * 6
        yield b"a" * (size - 6)
        yield b"\r\n--part--\r\n"

    for size, status in [(12, 200), (13, 413), (70000, 413)]:
        response = client().post(
            "/api/v1/import",
            content=chunks(size),
            headers={"Content-Type": "multipart/form-data; boundary=part"},
        )
        assert response.status_code == status
