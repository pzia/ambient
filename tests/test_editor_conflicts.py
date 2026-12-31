import json

import pytest

from ambient import core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    store.init()


def edit(oid, base, body, before, insert, pos=None):
    return core.Edit(
        oid=oid,
        base=base,
        pos=body.index(before) if pos is None else pos,
        before=before,
        insert=insert,
    )


def test_rebase_through_non_overlapping_machine_operations():
    with store.db(True) as d:
        sid = core.create(d)
        initial = "zéro\nun\ndeux\nfin"
        core.change(d, sid, edit("initial", 0, "", "", initial, 0))
        request = edit("human", 1, initial, "un", "one\n🟠")
        machine = [
            edit("tail", 1, initial, "", "\nappend 🐦", len(initial)),
            edit("before", 2, initial + "\nappend 🐦", "zéro", "zero 😀"),
            edit("middle", 3, "zero 😀\nun\ndeux\nfin\nappend 🐦", "", "début\r\n", 0),
        ]
        for op, origin in zip(
            machine, ("append", "upgrade", "chronological"), strict=True
        ):
            core.change(d, sid, op, origin)
        current = core.session(d, sid)
        rev = core.change(d, sid, request)
        expected = "début\r\nzero 😀\none\n🟠\ndeux\nfin\nappend 🐦"
        assert core.session(d, sid)["body"] == expected
        applied = d.execute(
            "select rev,origin,payload from ops where oid='human'"
        ).fetchone()
        assert applied["rev"] == rev == current["rev"] + 1
        assert applied["origin"] == "human"
        payload = json.loads(applied["payload"])
        assert payload["base"] == current["rev"]
        assert payload["pos"] == len("début\r\nzero 😀\n")
        assert core.change(d, sid, request) == rev
        assert core.session(d, sid)["body"] == expected
        assert d.execute("select count(*) from ops").fetchone()[0] == 5
        with pytest.raises(core.Conflict):
            core.change(
                d,
                sid,
                request.model_copy(update={"insert": "autre"}),
            )
        replay = ""
        for row in d.execute("select payload from ops where sid=? order by rev", (sid,)):
            op = core.Edit.model_validate_json(row["payload"])
            assert replay[op.pos : op.pos + len(op.before)] == op.before
            replay = replay[: op.pos] + op.insert + replay[op.pos + len(op.before) :]
        assert replay == expected


@pytest.mark.parametrize("origin", ["append", "chronological", "upgrade"])
def test_rebase_before_and_after_human_range(origin):
    with store.db(True) as d:
        sid = core.create(d)
        initial = "alpha\nbeta\nomega"
        core.change(d, sid, edit("initial", 0, "", "", initial, 0))
        before = edit("machine-before", 1, initial, "alpha", "ALPHA🚀")
        core.change(d, sid, before, origin)
        after_body = core.session(d, sid)["body"]
        after = edit("machine-after", 2, after_body, "omega", "OMEGA😀")
        core.change(d, sid, after, origin)
        request = edit("human", 1, initial, "beta", "BÊTA🐦")
        core.change(d, sid, request)
        assert core.session(d, sid)["body"] == "ALPHA🚀\nBÊTA🐦\nOMEGA😀"


def test_human_overlap_still_conflicts():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, edit("initial", 0, "", "", "abc", 0))
        core.change(d, sid, edit("first", 1, "abc", "abc", "premier"))
        with pytest.raises(core.Conflict):
            core.change(d, sid, edit("second", 1, "abc", "abc", "second"))
        assert core.session(d, sid)["body"] == "premier"
        with pytest.raises(core.Conflict):
            core.change(
                d,
                sid,
                edit("machine-overlap", 2, "premier", "premier", "machine"),
                "upgrade",
            )
            core.change(d, sid, edit("stale", 2, "premier", "premier", "humain"))
        assert core.session(d, sid)["body"] == "machine"


@pytest.mark.parametrize(
    ("origin", "machine", "expected"),
    [
        ("append", edit("machine", 1, "fin", "", " suite", 3), "fin suite🐦"),
        ("upgrade", edit("machine", 1, "fin", "fin", "fin!"), "fin!🐦"),
    ],
)
def test_end_edit_is_exactly_once(origin, machine, expected):
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, edit("initial", 0, "", "", "fin", 0))
        core.change(d, sid, machine, origin)
        request = edit("human", 1, "fin", "", "🐦", 3)
        rev = core.change(d, sid, request)
        assert core.session(d, sid)["body"] == expected
        assert core.change(d, sid, request) == rev
        assert core.session(d, sid)["body"] == expected
        assert core.session(d, sid)["body"].count("🐦") == 1


def test_unicode_crlf_and_multiline_rebase():
    with store.db(True) as d:
        sid = core.create(d)
        initial = "A🐦é\r\nbeta\r\nfin"
        core.change(d, sid, edit("initial", 0, "", "", initial, 0))
        body = core.session(d, sid)["body"]
        core.change(
            d,
            sid,
            edit("machine", 1, body, "A🐦é", "Accents : àéîõü 😀"),
            "upgrade",
        )
        request = edit("human", 1, initial, "beta", " première\r\ndeuxième 🟠")
        core.change(d, sid, request)
        assert core.session(d, sid)["body"] == (
            "Accents : àéîõü 😀\r\n première\r\ndeuxième 🟠\r\nfin"
        )


def test_overlapping_upgrade_is_reversible_proposal_and_does_not_block_others():
    with store.db(True) as d:
        sid = core.create(d)
        for asset, start in (("a", 0), ("b", 1)):
            d.execute(
                "insert into assets(id,sid,start) values(?,?,?)", (asset, sid, start)
            )
        core.reconcile(d, sid, "a", "partial", "machine")
        core.reconcile(d, sid, "b", "partial", "autre")
        body = core.session(d, sid)["body"]
        core.change(d, sid, edit("human", 2, body, "machine", "correction 🐦"))
        rev = core.session(d, sid)["rev"]
        core.reconcile(d, sid, "a", "nano", "version machine")
        assert core.session(d, sid)["body"] == "correction 🐦\nautre"
        assert core.session(d, sid)["rev"] == rev
        proposal = d.execute(
            "select * from documents where sid=? and kind='stt_proposal:nano'",
            (sid,),
        ).fetchone()
        assert proposal["source"] == "a"
        assert proposal["value"] == "version machine"
        assert not d.execute(
            "select 1 from ops where oid='audio:a:nano'"
        ).fetchone()
        core.reconcile(d, sid, "a", "nano", "version machine")
        assert core.session(d, sid)["rev"] == rev
        assert d.execute(
            "select count(*) from documents where sid=? and kind='stt_proposal:nano'",
            (sid,),
        ).fetchone()[0] == 1
        core.reconcile(d, sid, "b", "tiny", "autre final")
        assert core.session(d, sid)["body"] == "correction 🐦\nautre final"


def test_non_overlapping_human_edit_does_not_block_upgrade():
    with store.db(True) as d:
        sid = core.create(d)
        d.execute("insert into assets(id,sid,start) values('a',?,0)", (sid,))
        core.reconcile(d, sid, "a", "partial", "machine")
        body = core.session(d, sid)["body"]
        core.change(d, sid, edit("note", 1, body, "", "! note\n", 0))
        core.reconcile(d, sid, "a", "nano", "version finale")
        assert core.session(d, sid)["body"] == "! note\nversion finale"
        assert not d.execute(
            "select 1 from documents where kind like 'stt_proposal:%'"
        ).fetchone()
