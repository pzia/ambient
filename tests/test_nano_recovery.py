import json
import threading
import uuid
from contextlib import contextmanager

import pytest

from ambient import api, audio, core, jobs, nano_group, store
from ambient.config import SAMPLE_RATE, Settings
from ambient.timeline import AudioReference


class InjectedCrash(BaseException):
    pass


def pcm_frame(value: int) -> bytes:
    return value.to_bytes(2, "little", signed=True) * 640


SPEECH = pcm_frame(1000)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()
    api.configure(Settings(profiles=["nano"], idle_seconds=0))
    monkeypatch.setattr(jobs, "available", lambda *args: True)
    monkeypatch.setattr(jobs, "admission", lambda seconds: "OK")
    monkeypatch.setattr(jobs, "should_yield", lambda job: False)
    with store.db(True) as d:
        sid = core.create(d, "test")
    return sid


def make_clip(sid, start, ms=5000):
    aid = uuid.uuid4().hex
    audio.save(SPEECH * (ms // 40), "mic", start, sid=sid, aid=aid)
    return aid


def make_v2_clip(
    sid,
    start_sample,
    end_sample,
    leading_overlap=0,
    trailing_overlap=0,
):
    sample_count = end_sample - start_sample
    assert sample_count % 640 == 0
    aid = uuid.uuid4().hex
    reference = AudioReference(
        source="mic",
        clock_domain="capture-test:0",
        time_base="source-relative",
        start_sample=start_sample,
        end_sample=end_sample,
        pcm_samples=sample_count,
        segmentation_version=2,
        vad_version="energy-v1",
        frame_ms=20,
        forced_max_duration=trailing_overlap > 0,
        leading_overlap_samples=leading_overlap,
        trailing_overlap_samples=trailing_overlap,
        threshold_rms=180.0,
    )
    audio.save(
        SPEECH * (sample_count // 640),
        "mic",
        start_sample / SAMPLE_RATE,
        sid=sid,
        aid=aid,
        reference=reference,
    )
    return aid


def group_for(sid):
    with store.db() as d:
        groups = nano_group.pending_groups(d)
    assert len(groups) == 1
    return groups[0]


def build_group(sid):
    with store.db(True) as d:
        group = group_for(sid)
        aid, job_id = nano_group.build_group_asset(d, group)
    return aid, job_id, group


def technical_paths():
    hot = store.root() / "hot"
    return [
        path
        for path in hot.iterdir()
        if nano_group.TECH_ID_RE.fullmatch(path.name)
        or nano_group.TMP_TECH_ID_RE.fullmatch(path.name)
    ]


def original_states(aid1, aid2):
    with store.db() as d:
        return {
            row["asset"]: row["state"]
            for row in d.execute(
                "select asset,state from jobs where asset in (?,?)", (aid1, aid2)
            )
        }


def test_v2_overlap_is_rejected_even_when_metadata_matches(env):
    make_v2_clip(env, 0, 32000, trailing_overlap=6400)
    make_v2_clip(env, 25600, 57600, leading_overlap=6400)
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_v2_contiguous_clips_remain_groupable(env):
    make_v2_clip(env, 0, 32000)
    make_v2_clip(env, 32000, 64000)
    with store.db() as d:
        groups = nano_group.pending_groups(d)
    assert len(groups) == 1
    assert len(groups[0]) == 2


def test_legacy_overlap_is_rejected(env):
    make_clip(env, 0)
    make_clip(env, 4.5)
    with store.db() as d:
        assert nano_group.pending_groups(d) == []


def test_word_spanning_boundary_is_preserved_once(env):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    events = [
        {
            "text": "cheval",
            "words": [{"text": "cheval", "offsets": {"from": 4500, "to": 5500}}],
        }
    ]
    with store.db(True) as d:
        group = group_for(env)
        aid, job_id = nano_group.build_group_asset(d, group)
        nano_group.distribute(d, group, {"id": job_id}, "cheval", events)
    with store.db() as d:
        first = d.execute("select * from jobs where asset=?", (aid1,)).fetchone()
        second = d.execute("select * from jobs where asset=?", (aid2,)).fetchone()
        word = json.loads(first["events"])[0]["words"][0]
        assert first["result"] == "cheval"
        assert second["result"] == ""
        assert json.loads(second["events"]) == []
        assert word["offsets"] == {"from": 4500, "to": 5500}
        assert word["crosses_boundary"] is True
        assert word["boundary_asset"] == aid2
        assert core.session(d, env)["body"].count("cheval") == 1
        assert d.execute("select state from jobs where asset=?", (aid,)).fetchone()[0] == "completed"
    jobs.recover_jobs()
    jobs.recover_jobs()
    with store.db() as d:
        assert core.session(d, env)["body"].count("cheval") == 1
        assert d.execute("select count(*) from assets where id=?", (aid,)).fetchone()[0] == 1
        assert {p["id"] for p in core.transcript(d, env)["passages"]} == {aid1, aid2}
        assert {row["asset"] for row in api.raw(env)} == {aid1, aid2}
    assert (store.root() / "hot" / aid).is_file()


def test_recovery_removes_only_technical_orphans(env):
    original = make_clip(env, 0)
    hot = store.root() / "hot"
    orphan = hot / ("tech-" + "a" * 32)
    temporary = hot / ("tmp-tech-" + "b" * 32)
    unrelated = hot / "unrelated"
    unusual = hot / "tech-not-a-valid-id"
    orphan.write_bytes(b"orphan")
    temporary.write_bytes(b"partial")
    unrelated.write_bytes(b"keep")
    unusual.write_bytes(b"keep unusual")
    orphan_key = "timeline:tech-" + "c" * 32
    unusual_key = "timeline:tech-not-a-valid-id"
    with store.db(True) as d:
        d.execute("insert into runtime(key,value) values(?,?)", (orphan_key, "{}"))
        d.execute("insert into runtime(key,value) values(?,?)", (unusual_key, "{}"))
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            (unusual.name, env, "mic", 0, 1, "d" * 64),
        )
        d.execute(
            "insert into jobs(asset,profile,state) values(?,'nano','running')",
            (unusual.name,),
        )
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert not orphan.exists()
    assert not temporary.exists()
    assert unrelated.read_bytes() == b"keep"
    assert unusual.read_bytes() == b"keep unusual"
    assert (hot / original).is_file()
    with store.db() as d:
        assert d.execute("select 1 from runtime where key=?", (orphan_key,)).fetchone() is None
        assert d.execute("select 1 from runtime where key=?", (unusual_key,)).fetchone() is not None
        assert d.execute("select 1 from assets where id=?", (unusual.name,)).fetchone() is not None


def test_write_crash_recovers_temporary_file(env, monkeypatch):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    group = group_for(env)

    def fail_replace(source, target):
        raise InjectedCrash

    monkeypatch.setattr(nano_group.os, "replace", fail_replace)
    with pytest.raises(InjectedCrash):
        with store.db(True) as d:
            nano_group.build_group_asset(d, group)
    assert any(path.name.startswith("tmp-tech-") for path in technical_paths())
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}
    assert (store.root() / "hot" / aid1).is_file()
    assert (store.root() / "hot" / aid2).is_file()


def test_commit_boundary_crash_recovers_published_target(env):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    group = group_for(env)

    @contextmanager
    def crash_before_commit(write=False):
        with store.db(write) as d:
            yield d
            if write:
                raise InjectedCrash

    with pytest.raises(InjectedCrash):
        with crash_before_commit(True) as d:
            nano_group.build_group_asset(d, group)
    assert len(technical_paths()) == 1
    with store.db() as d:
        assert d.execute("select count(*) from assets where id like 'tech-%'").fetchone()[0] == 0
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}


def test_checksum_fault_recovers_published_target(env, monkeypatch):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    group = group_for(env)

    class WrongDigest:
        def hexdigest(self):
            return "0" * 64

    monkeypatch.setattr(nano_group.hashlib, "file_digest", lambda *args: WrongDigest())
    with pytest.raises(ValueError, match="NANO_GROUP.CHECKSUM"):
        with store.db(True) as d:
            nano_group.build_group_asset(d, group)
    assert len(technical_paths()) == 1
    jobs.recover_jobs()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}


def test_inference_fault_retries_originals_without_technical_assets(env, monkeypatch):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)

    def fail_infer(job, threads):
        raise RuntimeError("injected inference failure")

    monkeypatch.setattr(jobs, "infer", fail_infer)
    assert jobs.step()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}
    with store.db() as d:
        assert [row[0] for row in d.execute("select tries from jobs order by id")] == [1, 1]
        assert core.session(d, env)["body"] == ""
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert technical_paths() == []


def test_distribution_crash_rolls_back_then_retries_once(env, monkeypatch):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    real_distribute = nano_group.distribute
    events = [
        {
            "text": "bonjour monde",
            "words": [
                {"text": "bonjour", "offsets": {"from": 0, "to": 1000}},
                {"text": "monde", "offsets": {"from": 6000, "to": 7000}},
            ],
        }
    ]
    monkeypatch.setattr(jobs, "infer", lambda *args: ("bonjour monde", events))

    def crash_distribution(d, group, group_job, text, events):
        row = group[0]
        core.finish(
            d,
            {
                "id": row["job_id"],
                "sid": row["sid"],
                "asset": row["asset"],
                "profile": "nano",
            },
            "partiel",
        )
        raise InjectedCrash

    monkeypatch.setattr(nano_group, "distribute", crash_distribution)
    with pytest.raises(InjectedCrash):
        jobs.step()
    with store.db() as d:
        assert core.session(d, env)["body"] == ""
        assert d.execute("select count(*) from ops").fetchone()[0] == 0
        assert d.execute("select count(*) from assets where id like 'tech-%'").fetchone()[0] == 1
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}
    monkeypatch.setattr(nano_group, "distribute", real_distribute)
    assert jobs.step()
    jobs.recover_jobs()
    with store.db() as d:
        body = core.session(d, env)["body"]
        assert body.count("bonjour") == 1
        assert body.count("monde") == 1
        assert d.execute("select count(*) from assets where id like 'tech-%'").fetchone()[0] == 1


def test_cleanup_fault_blocks_reset_until_retry(env, monkeypatch):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    aid, job_id, group = build_group(env)
    real_remove = nano_group.remove_file

    def fail_remove(path):
        raise OSError("injected cleanup failure")

    monkeypatch.setattr(nano_group, "remove_file", fail_remove)
    with pytest.raises(OSError, match="injected cleanup failure"):
        jobs.recover_jobs()
    assert original_states(aid1, aid2) == {aid1: "running", aid2: "running"}
    with store.db() as d:
        assert d.execute("select 1 from assets where id=?", (aid,)).fetchone() is not None
    monkeypatch.setattr(nano_group, "remove_file", real_remove)
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}


def test_stale_group_claim_is_rejected_and_recovered(env):
    aid1 = make_clip(env, 0)
    aid2 = make_clip(env, 5.5)
    group = group_for(env)
    with store.db(True) as d:
        d.execute("update jobs set state='running' where asset=?", (aid1,))
    with pytest.raises(ValueError, match="NANO_GROUP.JOB_STATE"):
        with store.db(True) as d:
            nano_group.build_group_asset(d, group)
    jobs.recover_jobs()
    jobs.recover_jobs()
    assert technical_paths() == []
    assert original_states(aid1, aid2) == {aid1: "pending", aid2: "pending"}


def test_claim_is_atomic_across_workers(env, monkeypatch):
    aid = make_clip(env, 0)
    started = threading.Event()
    release = threading.Event()
    calls = []
    results = []
    errors = []
    events = [{"text": "bonjour", "words": []}]

    def controlled_infer(job, threads):
        calls.append(job["id"])
        started.set()
        assert release.wait(5)
        return "bonjour", events

    def run_step():
        try:
            results.append(jobs.step())
        except BaseException as error:
            errors.append(error)

    monkeypatch.setattr(jobs, "infer", controlled_infer)
    first = threading.Thread(target=run_step)
    second = threading.Thread(target=run_step)
    first.start()
    assert started.wait(5)
    second.start()
    second.join(5)
    finished_before_release = not second.is_alive()
    release.set()
    first.join(5)
    second.join(5)
    assert finished_before_release
    assert not first.is_alive() and not second.is_alive()
    assert errors == []
    assert sorted(results) == [False, True]
    assert len(calls) == 1
    with store.db() as d:
        job = d.execute("select * from jobs where asset=?", (aid,)).fetchone()
        assert job["state"] == "completed"
        assert job["result"] == "bonjour"
        assert d.execute("select count(*) from ops").fetchone()[0] == 1
        assert core.session(d, env)["body"] == "bonjour"
