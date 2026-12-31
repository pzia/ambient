"""#150/#151 — real SQLite and REST, synthetic PCM and recognition events."""

import asyncio
import json
import sqlite3
import time

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from ambient import access, api, audio, core, store

LEFT = "a" * 32
RIGHT = "b" * 32
P = "/api/v1/sessions"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()
    with TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    ) as c:
        yield c


def pair(profile="tiny"):
    with store.db(True) as d:
        sid = core.create(d)
    for i, (aid, word) in enumerate([(LEFT, "un"), (RIGHT, "deux")]):
        audio.save(bytes([0, i + 1]) * 16000, "mic", float(i), sid=sid, aid=aid)
        with store.db(True) as d:
            core.reconcile(d, sid, aid, "partial", word)
            d.execute(
                "insert into speaker_assignments(sid,asset,alias) values(?,?,?)",
                (sid, aid, word),
            )
    with store.db(True) as d:
        d.execute(
            "update jobs set state='completed',result='un',events='[1]' where asset=?",
            (LEFT,),
        )
        d.execute("update jobs set profile=? where asset=?", (profile, RIGHT))
        d.execute(
            """insert into job_versions(job_id,asset,profile,result,events,created)
               select id,asset,profile,'ancienne','[2]',1 from jobs"""
        )
    return sid


def replay(sid, after=0, body=""):
    for event in api.changes(sid, after):
        op = json.loads(event.payload)
        assert event.rev == after + 1 and op["base"] == after
        pos = op["pos"]
        end = pos + len(op["before"])
        assert pos <= len(body) and body[pos:end] == op["before"]
        body = body[:pos] + op["insert"] + body[end:]
        after = event.rev
    with store.db() as d:
        s = core.session(d, sid)
        assert (after, body) == (s["rev"], s["body"])
    return body


@pytest.mark.parametrize("profile", ["tiny", "nano"])
@pytest.mark.parametrize("cut", [2, 3])
def test_split_keeps_wav_job_version_and_speaker(client, profile, cut):
    sid = pair(profile)
    jobs = client.get(f"{P}/{sid}/raw").json()
    assert [j["state"] for j in jobs] == ["completed", "pending"]
    assert [j["profile"] for j in jobs] == ["tiny", profile]
    wav = {a: client.get(f"/api/v1/audio/{a}").content for a in [LEFT, RIGHT]}
    assert wav[LEFT] != wav[RIGHT]
    response = client.post(f"{P}/{sid}/split", json={"pos": cut})
    assert response.status_code == 200
    other = response.json()
    assert replay(sid) + replay(other) == "un\ndeux"
    for owner, job in zip((sid, other), jobs, strict=True):
        aid = job["asset"]
        assert client.get(f"{P}/{owner}/raw").json() == [job]
        session = client.get(f"{P}/{owner}").json()
        assert [p["id"] for p in session["passages"]] == [aid]
        expected = [0, 2] if owner == sid else [0, 7 - cut]
        assert session["passages"][0]["range"] == expected
        assert session["passages"][0]["timeline"]["source"] == "mic"
        assert client.get(f"/api/v1/audio/{aid}").content == wav[aid]
        assert wav[aid].startswith(b"RIFF")
        history = client.get(
            f"/api/v1/assets/{aid}/versions", params={"profile": job["profile"]}
        ).json()
        assert [(h["result"], h["events"]) for h in history] == [("ancienne", "[2]")]
        with store.db() as d:
            assert [r["asset"] for r in core.speaker_assignments(d, owner)] == [aid]


def test_atomic_rollback_on_late_split_failure(client):
    sid = pair()
    with store.db(True) as d:
        d.execute("""create trigger fail_split before insert on runtime
                  when new.key like 'split:%' begin select raise(abort,'test'); end""")

    def snapshot():
        with store.db() as d:
            return [
                [tuple(r) for r in d.execute("select * from " + table)]
                for table in (
                    "sessions",
                    "ops",
                    "assets",
                    "jobs",
                    "job_versions",
                    "speaker_assignments",
                    "runtime",
                    "search",
                )
            ]

    before = snapshot()
    with pytest.raises(sqlite3.IntegrityError):
        api.split(sid, api.SplitRequest(pos=3))
    assert snapshot() == before


def test_inflight_finish_uses_current_owner_and_keeps_correction(client):
    sid = pair("nano")
    with store.db(True) as d:
        d.execute("update jobs set state='running' where asset=?", (RIGHT,))
        job = d.execute(
            "select jobs.*,sid from jobs join assets on asset=assets.id where asset=?",
            (RIGHT,),
        ).fetchone()
        core.change(
            d,
            sid,
            core.Edit(oid="x" * 100, base=2, pos=3, before="deux", insert="édité 🐦"),
        )
        other = core.split(d, sid, 3)
        dest = core.create(d)
        core.change(
            d, dest, core.Edit(oid="init", base=0, pos=0, before="", insert="avant")
        )
        core.merge(d, dest, other)
        assert core.anchors(d, dest) == {RIGHT: [6, 13]}
        assert core.anchors(d, other) == {}
        assert core.anchors(d, sid) == {LEFT: [0, 2]}
        assert all(len(r[0]) <= 100 for r in d.execute("select oid from ops"))
        assert core.session(d, dest)["body"] == "avant\nédité 🐦"
        core.finish(d, job, "sortie tardive")
        assert (
            d.execute("select sid from documents where source=?", (RIGHT,)).fetchone()[
                0
            ]
            == dest
        )
        assert core.session(d, dest)["body"] == "avant\nédité 🐦"
        assert any(
            x["origin"] == "human" and x["start"] == 6 and x["end"] == 13
            for x in core.provenance_spans(d, dest)
        )
        suite = core.split(d, dest, 6)
        assert core.anchors(d, suite) == {RIGHT: [0, 7]}
        core.reconcile(d, suite, RIGHT, "nano", "autre")
    assert replay(suite) == "édité 🐦"
    assert replay(sid) == "un\n"
    assert replay(dest) == "avant\n"
    assert replay(other) == "édité 🐦"


def test_repeated_moves_allow_unedited_upgrades(client):
    sid = pair()
    with store.db(True) as d:
        other = core.split(d, sid, 3)
        core.reconcile(d, other, RIGHT, "tiny", "nouveau")
        target = core.create(d)
        core.merge(d, target, other)
        core.reconcile(d, target, RIGHT, "nano", "final")
        assert core.anchors(d, target) == {RIGHT: [0, 5]}
        assert core.session(d, target)["body"] == "final"
    assert replay(other) == "nouveau"
    assert replay(target) == "final"


def test_reconnect_after_manual_merge_and_split(client):
    with store.db(True) as d:
        sid, source = core.create(d), core.create(d)
        for owner, value in [(sid, "abc"), (source, "def")]:
            core.change(
                d, owner, core.Edit(oid=value, base=0, pos=0, before="", insert=value)
            )

    async def reconnect(last):
        request = Request(
            {"type": "http", "headers": [(b"last-event-id", str(last).encode())]}
        )
        response = await api.events(sid, request, after=0)
        async for message in response.body_iterator:
            if message.startswith(":"):
                break
            yield json.loads(message.split("data: ")[1])
        await response.body_iterator.aclose()

    async def read(last):
        return [r async for r in reconnect(last)]

    assert client.post(f"{P}/{sid}/merge", json={"source_sid": source}).json() == 2
    assert replay(sid, 1, "abc") == "abc\ndef"
    other = client.post(f"{P}/{sid}/split", json={"pos": 4}).json()
    assert replay(other) == "def"
    assert replay(sid) == "abc\n"
    events = asyncio.run(read(1))
    assert [(r["rev"], r["origin"]) for r in events] == [(2, "human"), (3, "human")]
    assert json.loads(events[0]["payload"])["insert"] == "\ndef"
    assert json.loads(events[1]["payload"])["before"] == "def"
    assert asyncio.run(read(2)) == events[1:]
    stale = {"oid": "late", "base": 2, "pos": 4, "before": "def", "insert": "autre"}
    assert client.post(f"{P}/{sid}/operations", json=stale).status_code == 409
    assert (
        client.post(
            f"{P}/{other}/operations", json={**stale, "base": 1, "pos": 0}
        ).json()
        == 2
    )
    assert replay(other) == "autre"


def test_active_session_and_interior_cut_are_atomic_conflicts(client):
    sid = pair()
    with store.db(True) as d:
        target = core.create(d)
        d.execute("update sessions set active=? where id=?", (time.time(), sid))
    assert client.post(f"{P}/{sid}/split", json={"pos": 3}).status_code == 409
    for dest, src in [(sid, target), (target, sid)]:
        assert (
            client.post(f"{P}/{dest}/merge", json={"source_sid": src}).status_code
            == 409
        )
    with store.db(True) as d:
        d.execute("update sessions set active=? where id=?", (time.time() - 301, sid))
    assert client.post(f"{P}/{sid}/split", json={"pos": 5}).status_code == 409
    assert replay(sid) == "un\ndeux"
    assert client.post(f"{P}/{sid}/split", json={"pos": 3}).status_code == 200


def test_explicit_version_stays_reversible_after_moves(client):
    sid = pair()
    with store.db(True) as d:
        d.execute(
            "update jobs set state='completed',result='deux' where asset=?", (RIGHT,)
        )
        d.execute(
            "insert into jobs(asset,profile,state,result) values(?,'nano','completed','deuxième')",
            (RIGHT,),
        )
        other = core.split(d, sid, 3)
        core.select_asset_version(d, other, RIGHT, "nano")
        target = core.create(d)
        core.merge(d, target, other)
        core.reconcile(d, target, RIGHT, "turbo", "automatique")
        assert core.session(d, target)["body"] == "deuxième"
        with pytest.raises(KeyError):
            core.select_asset_version(d, sid, RIGHT, "tiny")
        core.select_asset_version(d, target, RIGHT, "tiny")
        assert core.session(d, target)["body"] == "deux"
        core.change(
            d,
            target,
            core.Edit(oid="corr", base=2, pos=0, before="deux", insert="humain"),
        )
        with pytest.raises(ValueError, match="HUMAN_EDIT_CONFLICT"):
            core.select_asset_version(d, target, RIGHT, "nano")
    assert replay(target) == "humain"
