import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ambient import access, api, core, live, store
from ambient.reconciliation import (
    CONFIDENCE_THRESHOLD,
    TIMER_POLICIES,
    EngineCapabilities,
    HypothesisWord,
    RecognitionRun,
    ReconciliationState,
    ReferenceInterval,
    SampleRange,
    Segmentation,
    TextOperation,
    TimeMap,
    TranscriptHypothesis,
    apply_operations,
    calibrate_time_map,
    canonicalize,
    complete_escalation,
    create_consolidation,
    digest,
    get_state,
    record_recognition,
    register_audio_reference,
    render_proposal,
    request_batch,
    request_escalation,
    review_proposal,
    save_state,
)
from ambient.timeline import AudioReference


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def make_reference(
    source="mic",
    domain="domain-a",
    start=0,
    end=16000,
    unix=1000.0,
):
    return AudioReference(
        source=source,
        clock_domain=domain,
        time_base="unix",
        start_sample=start,
        end_sample=end,
        start_unix=unix,
        pcm_samples=end - start,
        segmentation_version=2,
        vad_version="fixture-v1",
        frame_ms=20,
        threshold_rms=1.0,
    )


def make_interval(start=0, end=16000, confidence=0.95, provenance="fixture"):
    return ReferenceInterval(
        start_sample=start,
        end_sample=end,
        confidence=confidence,
        provenance=provenance,
    )


def make_run(
    sid,
    engine,
    run_id,
    start=0,
    end=16000,
    interval_confidence=0.95,
    timestamps=False,
    confidence_capability=False,
):
    bounds = SampleRange(start_sample=start, end_sample=end)
    return RecognitionRun(
        id=run_id,
        sid=sid,
        engine=engine,
        model=engine + "-fixture",
        version="1",
        capabilities=EngineCapabilities(
            words=timestamps,
            timestamps=timestamps,
            confidence=confidence_capability,
        ),
        input_assets=[engine + "-asset"],
        interval=make_interval(start, end, interval_confidence),
        segmentation=Segmentation(version=1, input=bounds, fresh=bounds),
        input_sha256=digest({"run": run_id}),
        provenance="synthetic-fixture",
    )


def make_hypothesis(
    run,
    text,
    hypothesis_id,
    start=None,
    end=None,
    confidence=None,
    interval_confidence=None,
):
    return TranscriptHypothesis(
        id=hypothesis_id,
        run_id=run.id,
        sid=run.sid,
        text=text,
        interval=make_interval(
            run.interval.start_sample if start is None else start,
            run.interval.end_sample if end is None else end,
            run.interval.confidence
            if interval_confidence is None
            else interval_confidence,
        ),
        confidence=confidence,
        provenance="synthetic-fixture",
    )


def create_session(d, created=1000.0, pin=0):
    sid = core.create(d)
    d.execute(
        "update sessions set created=?,active=?,pin=? where id=?",
        (created, created, pin, sid),
    )
    return sid


def test_runtime_schema_preserves_sql_schema_and_survives_reinit():
    with store.db(True) as d:
        sid = create_session(d)
        before = [tuple(row) for row in d.execute("select type,name,sql from sqlite_master order by name")]
        register_audio_reference(d, sid, "a" * 32, make_reference())
        after = [tuple(row) for row in d.execute("select type,name,sql from sqlite_master order by name")]
        assert before == after
        assert d.execute("pragma user_version").fetchone()[0] == store.SCHEMA_VERSION
    store.init()
    with store.db() as d:
        state = get_state(d, sid)
        assert state.version == 1
        assert state.assets["a" * 32].start_sample == 0
        assert state.time_maps[0].confidence == 0.5


def test_time_map_applies_drift_and_separate_resume_domains():
    time_map = TimeMap(
        source="mic",
        clock_domain="domain-a",
        offset_samples=100,
        drift_ppm=100000,
        confidence=0.9,
        provenance="cross-correlation-fixture",
    )
    mapped = time_map.map_reference(make_reference(start=16000, end=32000))
    assert mapped.start_sample == 17700
    assert mapped.end_sample == 35300
    with store.db(True) as d:
        sid = create_session(d)
        register_audio_reference(d, sid, "a", make_reference(domain="before"))
        register_audio_reference(
            d, sid, "b", make_reference(domain="after", unix=1400.0)
        )
        state = get_state(d, sid)
        assert len(state.time_maps) == 2
        assert state.assets["a"].end_sample == 16000
        assert state.assets["b"].start_sample == 16000
        assert state.assets["b"].end_sample == 32000


def test_calibration_is_explicit_and_persistent():
    with store.db(True) as d:
        sid = create_session(d)
        register_audio_reference(d, sid, "a", make_reference())
        calibrate_time_map(d, sid, "mic", "domain-a", 32, 25.0, 0.97, "measured-fixture")
        state = get_state(d, sid)
        assert state.time_maps[0].offset_samples == 32
        assert state.time_maps[0].drift_ppm == 25
        assert state.time_maps[0].confidence == 0.97
        assert state.time_maps[0].provenance == "measured-fixture"


def test_conversation_uses_mapped_samples_before_wall_clock():
    with store.db(True) as d:
        sid = create_session(d)
        register_audio_reference(d, sid, "a", make_reference())
        continuous = make_reference(start=16000, end=32000, unix=9999.0)
        assert live.conversation(d, 9999.0, continuous) == sid
        register_audio_reference(d, sid, "b", continuous)
        beyond_gap = make_reference(
            start=303 * 16000, end=304 * 16000, unix=1001.0
        )
        assert live.conversation(d, 1001.0, beyond_gap) != sid


def test_recognition_capabilities_are_declared():
    with store.db(True) as d:
        sid = create_session(d)
        run = make_run(sid, "turbo", "run-turbo")
        run.capabilities.words = True
        word = HypothesisWord(text="monde", start_sample=1, end_sample=2)
        hypothesis = make_hypothesis(run, "Bonjour", "hyp-turbo")
        hypothesis.words = [word]
        with pytest.raises(ValueError, match="TIMESTAMPS_UNDECLARED"):
            record_recognition(d, run, hypothesis)
        hypothesis.words = []
        hypothesis.confidence = 0.4
        with pytest.raises(ValueError, match="CONFIDENCE_UNDECLARED"):
            record_recognition(d, run, hypothesis)
        hypothesis.confidence = None
        record_recognition(d, run, hypothesis)
        record_recognition(d, run, hypothesis)
        state = get_state(d, sid)
        assert len(state.runs) == 1
        assert len(state.hypotheses) == 1
        assert state.hypotheses[0].words == []


def test_tiny_nano_and_llm_audio_hypotheses_remain_distinct():
    with store.db(True) as d:
        sid = create_session(d)
        for engine in ("tiny", "nano", "llm_audio"):
            run = make_run(sid, engine, "run-" + engine)
            record_recognition(
                d, run, make_hypothesis(run, engine + " text", "hyp-" + engine)
            )
        state = get_state(d, sid)
        assert [run.engine for run in state.runs] == ["tiny", "nano", "llm_audio"]
        assert len(state.hypotheses) == 3
        assert len({item.text for item in state.hypotheses}) == 3


def test_canonicalization_deduplicates_only_with_time_and_text():
    with store.db(True) as d:
        sid = create_session(d)
        first = make_run(sid, "tiny", "run-tiny")
        first.input_assets = ["teleconference"]
        second = make_run(sid, "nano", "run-nano", start=1600, end=17600)
        second.input_assets = ["micro-local"]
        record_recognition(d, first, make_hypothesis(first, "Même texte", "hyp-tiny"))
        record_recognition(d, second, make_hypothesis(second, "Même texte", "hyp-nano"))
        canonicalize(d, sid)
        state = get_state(d, sid)
        assert len(state.spans) == 1
        assert set(state.spans[0].hypothesis_ids) == {"hyp-tiny", "hyp-nano"}
        assert {tuple(run.input_assets) for run in state.runs} == {
            ("teleconference",),
            ("micro-local",),
        }
        third = make_run(sid, "nano", "run-later", start=40000, end=56000)
        record_recognition(d, third, make_hypothesis(third, "Même texte", "hyp-later"))
        canonicalize(d, sid)
        state = get_state(d, sid)
        assert len(state.hypotheses) == 3
        assert len(state.spans) == 2


def test_low_confidence_and_disagreement_never_fuse():
    with store.db(True) as d:
        sid = create_session(d)
        first = make_run(sid, "tiny", "run-tiny", interval_confidence=0.79)
        second = make_run(sid, "nano", "run-nano", interval_confidence=0.95)
        record_recognition(d, first, make_hypothesis(first, "Texte", "hyp-tiny"))
        record_recognition(d, second, make_hypothesis(second, "Autre", "hyp-nano"))
        canonicalize(d, sid)
        state = get_state(d, sid)
        assert len(state.spans) == 2
        assert {span.status for span in state.spans} == {"contested"}
        assert CONFIDENCE_THRESHOLD == 0.8


def test_human_correction_is_not_overwritten():
    with store.db(True) as d:
        sid = create_session(d)
        run = make_run(sid, "tiny", "run-tiny")
        record_recognition(d, run, make_hypothesis(run, "Machine", "hyp-tiny"))
        canonicalize(d, sid)
        state = get_state(d, sid)
        span = state.spans[0]
        span.status = "corrected"
        span.text = "Correction humaine"
        save_state(d, state)
        other = make_run(sid, "nano", "run-nano")
        record_recognition(
            d, other, make_hypothesis(other, "Correction humaine", "hyp-nano")
        )
        canonicalize(d, sid)
        state = get_state(d, sid)
        assert len(state.spans) == 1
        assert state.spans[0].text == "Correction humaine"
        assert state.spans[0].status == "corrected"


def escalation_fixture(d, sid):
    tiny = make_run(sid, "tiny", "run-tiny", confidence_capability=True)
    nano = make_run(sid, "nano", "run-nano", confidence_capability=True)
    record_recognition(
        d, tiny, make_hypothesis(tiny, "Tiny", "hyp-tiny", confidence=0.4)
    )
    record_recognition(
        d, nano, make_hypothesis(nano, "Nano", "hyp-nano", confidence=0.5)
    )
    return tiny, nano


def test_escalation_is_idempotent_and_preserves_initial_hypotheses():
    with store.db(True) as d:
        sid = create_session(d)
        escalation_fixture(d, sid)
        args = dict(
            sid=sid,
            interval=make_interval(),
            hypothesis_ids=["hyp-tiny", "hyp-nano"],
            engine="llm_audio",
            model="audio-llm-fixture",
            motif="low-confidence-disagreement",
            now_unix=100.0,
        )
        request_id = request_escalation(d, **args)
        assert request_escalation(d, **args) == request_id
        assert len(get_state(d, sid).escalations) == 1
        run = make_run(sid, "llm_audio", "run-llm")
        run.input_assets = ["tiny-asset", "nano-asset"]
        run.model = "audio-llm-fixture"
        hypothesis = make_hypothesis(run, "Proposition LLM", "hyp-llm")
        assert complete_escalation(d, sid, request_id, run, hypothesis) == run.id
        assert complete_escalation(d, sid, request_id, run, hypothesis) == run.id
        state = get_state(d, sid)
        assert len(state.runs) == 3
        assert len(state.hypotheses) == 3
        assert state.escalations[0].status == "completed"
        assert state.escalations[0].run_id == run.id
        canonicalize(d, sid)
        assert all(span.status != "validated" for span in get_state(d, sid).spans)
        assert {"hyp-tiny", "hyp-nano"}.issubset(
            {item.id for item in get_state(d, sid).hypotheses}
        )


def test_escalation_guards_confidence_consent_budget_and_cooldown():
    with store.db(True) as d:
        sid = create_session(d)
        escalation_fixture(d, sid)
        with pytest.raises(ValueError, match="TIME_CONFIDENCE"):
            request_escalation(
                d,
                sid,
                make_interval(confidence=0.7),
                ["hyp-tiny", "hyp-nano"],
                "llm_audio",
                "fixture",
                "test",
                100.0,
            )
        with pytest.raises(ValueError, match="CONSENT"):
            request_escalation(
                d,
                sid,
                make_interval(),
                ["hyp-tiny", "hyp-nano"],
                "llm_audio",
                "fixture",
                "test",
                100.0,
                remote=True,
            )
        with pytest.raises(ValueError, match="BUDGET"):
            request_escalation(
                d,
                sid,
                make_interval(),
                ["hyp-tiny", "hyp-nano"],
                "llm_audio",
                "fixture",
                "test",
                100.0,
                depth=1,
                budget=1,
            )
        request_id = request_escalation(
            d,
            sid,
            make_interval(),
            ["hyp-tiny", "hyp-nano"],
            "llm_audio",
            "fixture",
            "test",
            100.0,
        )
        with pytest.raises(ValueError, match="ACYCLIC"):
            request_escalation(
                d,
                sid,
                make_interval(),
                ["hyp-tiny", "hyp-nano"],
                "llm_audio",
                "fixture",
                "test",
                101.0,
                parent_id=request_id,
            )
        other = make_run(sid, "nano", "run-other", confidence_capability=True)
        record_recognition(
            d, other, make_hypothesis(other, "Autre", "hyp-other", confidence=0.4)
        )
        assert request_escalation(
            d,
            sid,
            make_interval(),
            ["hyp-tiny", "hyp-other"],
            "llm_audio",
            "fixture",
            "test",
            101.0,
        ) == request_id
        assert len(get_state(d, sid).escalations) == 1


def test_escalation_hysteresis_requires_recovery_before_new_call():
    with store.db(True) as d:
        sid = create_session(d)
        escalation_fixture(d, sid)
        first = request_escalation(
            d,
            sid,
            make_interval(),
            ["hyp-tiny", "hyp-nano"],
            "llm_audio",
            "audio-llm-fixture",
            "test",
            0.0,
        )
        run = make_run(sid, "llm_audio", "run-llm")
        run.input_assets = ["tiny-asset", "nano-asset"]
        run.model = "audio-llm-fixture"
        complete_escalation(
            d, sid, first, run, make_hypothesis(run, "LLM", "hyp-llm")
        )
        low = make_run(sid, "nano", "run-low", confidence_capability=True)
        record_recognition(
            d, low, make_hypothesis(low, "Toujours discordant", "hyp-low", confidence=0.4)
        )
        wide = make_interval(end=56000)
        assert request_escalation(
            d,
            sid,
            wide,
            ["hyp-tiny", "hyp-low"],
            "llm_audio",
            "audio-llm-fixture",
            "test",
            1000.0,
        ) == first
        for engine in ("tiny", "nano"):
            recovered = make_run(
                sid,
                engine,
                "run-recovered-" + engine,
                start=40000,
                end=56000,
                confidence_capability=True,
            )
            record_recognition(
                d,
                recovered,
                make_hypothesis(
                    recovered,
                    "Stable",
                    "hyp-recovered-" + engine,
                    confidence=0.9,
                ),
            )
        canonicalize(d, sid)
        assert get_state(d, sid).recoveries
        another = make_run(sid, "nano", "run-another", confidence_capability=True)
        record_recognition(
            d,
            another,
            make_hypothesis(another, "Nouveau signal", "hyp-another", confidence=0.4),
        )
        second = request_escalation(
            d,
            sid,
            wide,
            ["hyp-tiny", "hyp-another"],
            "llm_audio",
            "audio-llm-fixture",
            "test",
            1001.0,
        )
        assert second != first
        assert len(get_state(d, sid).escalations) == 2


def test_targeted_batch_requires_retention_and_preserves_interval():
    with store.db(True) as d:
        sid = create_session(d)
        aid = "a" * 32
        sha = "b" * 64
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            (aid, sid, "mic", 1000.0, 1000, sha),
        )
        register_audio_reference(d, sid, aid, make_reference())
        run = make_run(sid, "nano", "run-nano")
        run.input_assets = [aid]
        record_recognition(d, run, make_hypothesis(run, "Texte", "hyp-nano"))
        with pytest.raises(ValueError, match="RETENTION"):
            request_batch(d, sid, make_interval(100, 200), ["hyp-nano"], 100.0)
        d.execute("update sessions set pin=1 where id=?", (sid,))
        request_id = request_batch(d, sid, make_interval(100, 200), ["hyp-nano"], 100.0)
        request = get_state(d, sid).escalations[0]
        assert request.id == request_id
        assert request.engine == "turbo"
        assert request.interval.start_sample == 100
        assert request.interval.end_sample == 200
        assert len(get_state(d, sid).runs) == 1
        turbo = make_run(sid, "turbo", "run-turbo", start=100, end=200)
        turbo.model = "whisper-large-v3-turbo"
        turbo.input_assets = [aid]
        complete_escalation(
            d,
            sid,
            request_id,
            turbo,
            make_hypothesis(turbo, "Texte ciblé", "hyp-turbo", start=100, end=200),
        )
        state = get_state(d, sid)
        assert len(state.runs) == 2
        assert state.runs[-1].input_assets == [aid]
        assert state.runs[-1].interval.start_sample == 100
        assert state.runs[-1].interval.end_sample == 200
        assert d.execute("select sha from assets where id=?", (aid,)).fetchone()[0] == sha


def test_consolidation_is_reversible_and_human_reviewed():
    with store.db(True) as d:
        sid = create_session(d)
        run = make_run(sid, "nano", "run-nano")
        record_recognition(d, run, make_hypothesis(run, "Bonjour monde", "hyp-nano"))
        canonicalize(d, sid)
        span = get_state(d, sid).spans[0]
        operation = TextOperation(
            span_id=span.id, start=8, end=13, before="monde", insert="univers"
        )
        proposal_id = create_consolidation(
            d, sid, [operation], "text-llm-fixture", "prompt-v1", 0.7, ["incertitude"]
        )
        state = get_state(d, sid)
        assert len(state.consolidation_runs) == 1
        assert len(state.runs) == 1
        assert state.proposals[0].status == "proposed"
        assert state.spans[0].interval == span.interval
        with pytest.raises(ValueError, match="REVIEW"):
            render_proposal(d, sid, proposal_id, "alice")
        with pytest.raises(ValueError, match="REVIEWER"):
            review_proposal(d, sid, proposal_id, True, " ")
        review_proposal(d, sid, proposal_id, True, "alice")
        forward = render_proposal(d, sid, proposal_id, "alice")
        assert forward[span.id] == "Bonjour univers"
        state = get_state(d, sid)
        state.spans[0].text = forward[span.id]
        save_state(d, state)
        reverted = render_proposal(d, sid, proposal_id, "alice", revert=True)
        assert reverted[span.id] == "Bonjour monde"
        state = get_state(d, sid)
        state.spans[0].text = reverted[span.id]
        save_state(d, state)
        assert get_state(d, sid).spans[0].text == "Bonjour monde"


def test_consolidation_rejects_human_span_and_stale_input():
    with store.db(True) as d:
        sid = create_session(d)
        run = make_run(sid, "nano", "run-nano")
        record_recognition(d, run, make_hypothesis(run, "Bonjour", "hyp-nano"))
        canonicalize(d, sid)
        state = get_state(d, sid)
        span = state.spans[0]
        operation = TextOperation(span_id=span.id, start=0, end=7, before="Bonjour", insert="Salut")
        span.status = "corrected"
        save_state(d, state)
        with pytest.raises(ValueError, match="HUMAN"):
            create_consolidation(d, sid, [operation], "llm", "v1", 0.5, [])
        span.status = "proposed"
        save_state(d, state)
        proposal_id = create_consolidation(d, sid, [operation], "llm", "v1", 0.5, [])
        state = get_state(d, sid)
        state.spans[0].text = "Modifié ailleurs"
        save_state(d, state)
        review_proposal(d, sid, proposal_id, True, "alice")
        with pytest.raises(ValueError, match="STALE"):
            render_proposal(d, sid, proposal_id, "alice")


def test_operation_schema_cannot_change_time_or_speaker():
    with pytest.raises(ValidationError):
        TextOperation(
            span_id="span",
            start=0,
            end=1,
            before="a",
            insert="b",
            timestamp=123,
            speaker="someone",
        )
    operation = TextOperation(span_id="span", start=0, end=1, before="a", insert="bc")
    assert apply_operations("a", [operation]) == "bc"
    assert apply_operations("bc", [operation], reverse=True) == "a"


def test_retry_provenance_and_operation_guards():
    with store.db(True) as d:
        sid = create_session(d)
        run = make_run(sid, "nano", "run-nano")
        hypothesis = make_hypothesis(run, "Original", "hyp-nano")
        record_recognition(d, run, hypothesis)
        with pytest.raises(ValueError, match="CONFLICT"):
            record_recognition(
                d, run, make_hypothesis(run, "Différent", "hyp-nano")
            )
        other = make_run(sid, "tiny", "run-tiny")
        invalid = make_hypothesis(other, "Texte", "hyp-tiny")
        invalid.interval = make_interval(confidence=1.0)
        with pytest.raises(ValueError, match="TIME_PROVENANCE"):
            record_recognition(d, other, invalid)
    with pytest.raises(ValueError, match="STALE"):
        apply_operations(
            "a", [TextOperation(span_id="span", start=2, end=2, before="", insert="x")]
        )
    with pytest.raises(ValueError, match="OVERLAP"):
        apply_operations(
            "x",
            [
                TextOperation(span_id="span", start=0, end=0, before="", insert="a"),
                TextOperation(span_id="span", start=0, end=0, before="", insert="b"),
            ],
        )
    with pytest.raises(ValidationError):
        TimeMap(
            source="mic",
            clock_domain="domain",
            offset_samples=0,
            drift_ppm=100001,
            confidence=0.9,
            provenance="fixture",
        )


def test_timer_policies_separate_capture_live_and_batch():
    assert set(TIMER_POLICIES) == {"capture", "live", "batch"}
    assert "first_partial.p95" in TIMER_POLICIES["live"]["metrics"]
    assert "tiny_final.p95" in TIMER_POLICIES["batch"]["metrics"]
    assert "frames_lost" in TIMER_POLICIES["capture"]["metrics"]


def test_reconciliation_api_is_typed_and_main_token_only():
    with store.db(True) as d:
        sid = create_session(d)
        register_audio_reference(d, sid, "a", make_reference())
    client = TestClient(api.app, base_url=api.URL)
    response = client.get(
        f"/api/v1/sessions/{sid}/reconciliation",
        headers={"Authorization": "Bearer " + access.token()},
    )
    assert response.status_code == 200
    assert response.json()["version"] == 1
    assert response.json()["sid"] == sid
    assert response.json()["assets"]["a"]["start_sample"] == 0
    denied = client.get(
        f"/api/v1/sessions/{sid}/reconciliation",
        headers={"Authorization": "Bearer " + access.reader_token()},
    )
    assert denied.status_code == 403
    missing = client.get(
        "/api/v1/sessions/999/reconciliation",
        headers={"Authorization": "Bearer " + access.token()},
    )
    assert missing.status_code == 404
    assert ReconciliationState(sid=sid).version == 1


def test_split_keeps_recognition_and_proposal_graph():
    from ambient.reconciliation import (
        EscalationRequest,
        RecoveryMarker,
        partition_for_split,
    )

    with store.db(True) as d:
        sid = create_session(d)
        run = make_run(sid, "nano", "nano", 16000, 32000)
        record_recognition(d, run, make_hypothesis(run, "Bonjour", "hyp-nano"))
        canonicalize(d, sid)
        span = get_state(d, sid).spans[0]
        op = TextOperation(
            span_id=span.id, start=0, end=7, before="Bonjour", insert="Salut"
        )
        proposal = create_consolidation(d, sid, [op], "fixture", "v1", 0.9, [])
        tiny = make_run(sid, "tiny", "tiny")
        record_recognition(d, tiny, make_hypothesis(tiny, "texte", "hyp-tiny"))
        state = get_state(d, sid)
        state.escalations.append(
            EscalationRequest(
                id="e",
                sid=sid,
                interval=run.interval,
                motif="fixture",
                hypothesis_ids=["hyp-nano"],
                input_assets=run.input_assets,
                engine="nano",
                model="fixture",
                input_sha256=run.input_sha256,
                idempotency_key=digest("e"),
                cooldown_until=0,
                budget=1,
                provenance="fixture",
            )
        )
        state.recoveries.append(
            RecoveryMarker(
                engine="nano",
                interval=run.interval,
                confidence=1,
                hypothesis_ids=["hyp-nano"],
                sequence=1,
            )
        )
        snapshot = state.model_copy(deep=True)
        left, right = partition_for_split(state, {"nano-asset"}, sid + 1)
        assert [r.id for r in left.runs] == ["tiny"]
        assert [r.id for r in right.runs] == ["nano"]
        assert [h.id for h in right.hypotheses] == ["hyp-nano"]
        assert [p.id for p in right.proposals] == [proposal]
        assert right.proposals[0].run_id == right.consolidation_runs[0].id
        assert [s.id for s in right.spans] == [span.id]
        for part in (left, right):
            for items in (
                part.runs,
                part.hypotheses,
                part.consolidation_runs,
                part.proposals,
                part.spans,
            ):
                assert all(item.sid == part.sid for item in items)
        assert right.escalations[0].sid == sid + 1
        assert right.recoveries == state.recoveries
        assert not left.escalations and not left.recoveries
        assert state == snapshot
        state.consolidation_runs[0].hypothesis_ids.append("hyp-tiny")
        with pytest.raises(core.Conflict):
            partition_for_split(state, {"nano-asset"}, sid + 1)
