import json

import pytest

from ambient import core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()


A = "a" * 32
B = "b" * 32
C = "c" * 32


def register(d, sid, aid, start):
    d.execute("insert into assets(id,sid,start) values(?,?,?)", (aid, sid, start))


def test_partial_before_asset_registration_keeps_audio_order():
    """Reproduction minimale #140 : échoue sur le main avant correctif."""
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        core.reconcile(d, sid, B, "partial", "B partiel", start=2.0)
        core.reconcile(d, sid, A, "tiny", "A final")
        register(d, sid, B, 2.0)
        core.reconcile(d, sid, B, "tiny", "B final")
        assert core.session(d, sid)["body"] == "A final\nB final"
        spans = core.anchors(d, sid)
        assert spans[A][0] < spans[B][0]


def test_final_before_first_partial():
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        core.reconcile(d, sid, A, "tiny", "A final")
        core.reconcile(d, sid, B, "partial", "B partiel", start=2.0)
        register(d, sid, B, 2.0)
        core.reconcile(d, sid, B, "tiny", "B final")
        assert core.session(d, sid)["body"] == "A final\nB final"


@pytest.mark.parametrize("first,second", [(A, B), (B, A)])
def test_two_registered_assets_completions_in_both_orders(first, second):
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        register(d, sid, B, 2.0)
        core.reconcile(d, sid, first, "tiny", first[0] * 5)
        core.reconcile(d, sid, second, "tiny", second[0] * 5)
        assert core.session(d, sid)["body"] == "aaaaa\nbbbbb"


def test_three_assets_inserted_out_of_order():
    with store.db(True) as d:
        sid = core.create(d)
        for aid, start in ((A, 1.0), (B, 2.0), (C, 3.0)):
            register(d, sid, aid, start)
        core.reconcile(d, sid, C, "tiny", "trois", start=3.0)
        core.reconcile(d, sid, A, "tiny", "un", start=1.0)
        core.reconcile(d, sid, B, "partial", "deux partiel", start=2.0)
        core.reconcile(d, sid, B, "tiny", "deux", start=2.0)
        assert core.session(d, sid)["body"] == "un\ndeux\ntrois"


def test_human_edit_between_calls_is_not_moved():
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        core.reconcile(d, sid, B, "partial", "B partiel", start=2.0)
        core.reconcile(d, sid, A, "tiny", "A final")
        core.change(
            d,
            sid,
            core.Edit(oid="manual", base=2, pos=0, before="A final", insert="A corrigé"),
        )
        register(d, sid, B, 2.0)
        core.reconcile(d, sid, B, "tiny", "B final")
        assert core.session(d, sid)["body"] == "A corrigé\nB final"


def test_retry_is_idempotent():
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        core.reconcile(d, sid, B, "partial", "B partiel", start=2.0)
        core.reconcile(d, sid, A, "tiny", "A final")
        rev = core.session(d, sid)["rev"]
        core.reconcile(d, sid, A, "tiny", "A final")
        core.reconcile(d, sid, B, "partial", "B partiel", start=2.0)
        assert core.session(d, sid)["rev"] == rev
        register(d, sid, B, 2.0)
        core.reconcile(d, sid, B, "tiny", "B final")
        rev = core.session(d, sid)["rev"]
        core.reconcile(d, sid, B, "tiny", "B final")
        assert core.session(d, sid)["rev"] == rev
        assert core.session(d, sid)["body"] == "A final\nB final"


def test_real_overlap_conflict_still_proposes():
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        core.reconcile(d, sid, A, "tiny", "A final")
        core.change(
            d,
            sid,
            core.Edit(oid="manual", base=1, pos=0, before="A final", insert="A humain"),
        )
        core.reconcile(d, sid, A, "nano", "A machine")
        assert core.session(d, sid)["body"] == "A humain"
        proposal = d.execute(
            "select value from documents where sid=? and kind='stt_proposal:nano'",
            (sid,),
        ).fetchone()
        assert proposal and proposal["value"] == "A machine"


def test_unknown_start_falls_back_to_append():
    with store.db(True) as d:
        sid = core.create(d)
        core.reconcile(d, sid, B, "partial", "B partiel")
        assert core.session(d, sid)["body"] == "B partiel"


def test_placement_events_are_sanitized(capsys):
    with store.db(True) as d:
        sid = core.create(d)
        register(d, sid, A, 1.0)
        core.reconcile(d, sid, B, "partial", "texte privé", start=2.0)
        core.reconcile(d, sid, A, "tiny", "A final")
    _, err = capsys.readouterr()
    events = [
        json.loads(line)
        for line in err.splitlines()
        if line.strip().startswith("{") and "TRANSCRIPT.RECONCILE" in line
    ]
    assert events, err
    for event in events:
        assert event["event"] == "TRANSCRIPT.RECONCILE"
        assert event["ids"]["asset"] in (A, B)
        assert "texte privé" not in json.dumps(event)
        assert "A final" not in json.dumps(event)
    inserted = [e for e in events if e["origin"] == "chronological"]
    assert inserted and inserted[0]["following"] == B
    assert inserted[0]["following_visible"] is False
