"""Tests de la commande de compaction — phase 1 simulation (#39).

Garantie centrale : aucune mutation des ops, snapshot vérifié obligatoire,
bloqueurs explicites, --apply refusé tant que la preuve d'équivalence n'existe pas.
"""

import json
import sqlite3
import sys

import pytest

from ambient import compact, core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


A = "a" * 32
B = "b" * 32


def make_chain(sid, aid=A, texts=("partiel 1", "partiel 2", "partiel 3")):
    """Ancre + chaîne d'upgrades partiels, commités avant toute lecture."""
    with store.db(True) as d:
        for i, text in enumerate(texts):
            core.reconcile(d, sid, aid, "partial", text, start=1.0 + i)


def new_session():
    with store.db(True) as d:
        return core.create(d)


def ops_count(sid):
    with store.db() as d:
        return d.execute("select count(*) from ops where sid=?", (sid,)).fetchone()[0]


def insert_op(d, sid, rev, origin, oid, pos, before, insert):
    payload = core.Edit(
        oid=oid, base=rev - 1, pos=pos, before=before, insert=insert
    ).model_dump_json()
    d.execute(
        "insert into ops(sid,rev,origin,payload,oid) values(?,?,?,?,?)",
        (sid, rev, origin, payload, oid),
    )


def test_inventory_and_candidate_chain():
    sid = new_session()
    make_chain(sid)
    report = compact.run(sid=sid)
    inv = report["inventory"]["sessions"][0]
    assert inv["sid"] == sid
    assert inv["ops"] == ops_count(sid)
    assert inv["by_origin"]["append"]["ops"] == 1
    assert inv["by_origin"]["upgrade"]["ops"] == 2
    chains = report["analysis"][0]["chains"]
    assert len(chains) == 1
    assert chains[0]["asset"] == A
    assert chains[0]["chain_ops"] == 2
    assert chains[0]["verdict"] == "candidate"
    assert chains[0]["blockers"] == []
    assert report["integrity"] == "ok"
    assert report["measurements"]["chains_candidates"] == 1


def test_simulation_never_mutates_ops():
    sid = new_session()
    make_chain(sid)
    with store.db() as d:
        before = d.execute(
            "select group_concat(payload) from ops where sid=?", (sid,)
        ).fetchone()[0]
    compact.run(sid=sid)
    compact.run(sid=sid, apply=True)
    with store.db() as d:
        after = d.execute(
            "select group_concat(payload) from ops where sid=?", (sid,)
        ).fetchone()[0]
    assert after == before


def test_human_edit_interleaved_blocks_chain():
    sid = new_session()
    with store.db(True) as d:
        core.reconcile(d, sid, A, "partial", "partiel 1", start=1.0)
        core.reconcile(d, sid, A, "partial", "partiel 2", start=1.0)
        # Édition humaine en fin de document : ne chevauche pas l'ancre, la
        # chaîne d'upgrades continue donc après elle (rev intercalée).
        core.change(
            d,
            sid,
            core.Edit(
                oid="manuel", base=2, pos=len("partiel 2"), before="", insert="\nnote"
            ),
            "human",
        )
        core.reconcile(d, sid, A, "partial", "partiel 3", start=1.0)
        chains = compact.analyze_session(d, sid)["chains"]
    assert len(chains) == 1
    assert chains[0]["chain_ops"] == 2
    assert chains[0]["verdict"] == "blocked"
    assert any(b.startswith("interleaved:human") for b in chains[0]["blockers"])


def test_edit_request_trace_blocks_chain():
    sid = new_session()
    make_chain(sid)
    with store.db(True) as d:
        oid = d.execute(
            "select oid from ops where sid=? and origin='upgrade' order by rev limit 1",
            (sid,),
        ).fetchone()[0]
        d.execute(
            "insert into runtime(key,value) values(?,?)",
            ("edit-request:" + oid, "{}"),
        )
        chains = compact.analyze_session(d, sid)["chains"]
    assert chains[0]["verdict"] == "blocked"
    assert any(b.startswith("edit-request:") for b in chains[0]["blockers"])


def test_overlapping_anchor_blocks_chain():
    """Chaînes construites en SQL direct : les plages du corps se chevauchent."""
    sid = new_session()
    with store.db(True) as d:
        insert_op(d, sid, 1, "append", "audio:" + A, 0, "", "AAAA")
        insert_op(d, sid, 2, "upgrade", "audio:" + A + ":partial:2", 0, "AAAA", "AAAAAA")
        insert_op(d, sid, 3, "upgrade", "audio:" + A + ":partial:3", 0, "AAAAAA", "AAAAAAAA")
        insert_op(d, sid, 4, "chronological", "audio:" + B, 2, "", "BB")
        insert_op(d, sid, 5, "upgrade", "audio:" + B + ":partial:5", 2, "BB", "bbbb")
        insert_op(d, sid, 6, "upgrade", "audio:" + B + ":partial:6", 2, "bbbb", "bbbbbb")
        chains = {c["asset"]: c for c in compact.analyze_session(d, sid)["chains"]}
    assert chains[A]["verdict"] == "blocked"
    assert any(b == "overlapping-anchor:" + B for b in chains[A]["blockers"])
    assert chains[A]["body_region"] == [0, 8]


def test_apply_creates_verified_snapshot_and_refuses():
    sid = new_session()
    make_chain(sid)
    before = ops_count(sid)
    report = compact.run(sid=sid, apply=True)
    assert report["apply"] is True
    assert report["apply_refused"] is True
    assert "preuve d'équivalence" in report["refusal"]
    snapshot = report["snapshot"]
    assert snapshot.endswith(".db")
    with sqlite3.connect(snapshot) as snap:
        assert snap.execute("pragma quick_check").fetchone()[0] == "ok"
        assert snap.execute("select count(*) from ops").fetchone()[0] == before
    assert ops_count(sid) == before


def test_snapshot_path_never_collides():
    from datetime import datetime

    now = datetime(2026, 1, 2, 3, 4, 5, 6)
    first = compact._snapshot_path(now)
    first.parent.mkdir(parents=True, exist_ok=True)
    first.touch()
    second = compact._snapshot_path(now)
    assert second != first
    assert second.name.endswith("-1.db")


def test_format_report_and_json_shape():
    sid = new_session()
    make_chain(sid)
    report = compact.run(sid=sid)
    text = compact.format_report(report)
    assert "simulation (phase 1, aucune suppression)" in text
    assert "Intégrité SQLite : ok" in text
    assert f"Session {sid}" in text
    assert "verdict candidate" in text
    json.dumps(report)  # sérialisable


def test_empty_base():
    report = compact.run()
    assert report["inventory"]["sessions"] == []
    assert report["measurements"]["ops_total"] == 0


def test_cli_simulation_and_apply_refusal(monkeypatch, capsys):
    from ambient import __main__ as cli

    sid = new_session()
    make_chain(sid)
    monkeypatch.setattr(sys, "argv", ["ambient", "compact", str(sid)])
    cli.main()
    out = capsys.readouterr().out
    assert "simulation" in out and "verdict candidate" in out

    monkeypatch.setattr(sys, "argv", ["ambient", "compact", str(sid), "--json"])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["phase"] == 1

    monkeypatch.setattr(sys, "argv", ["ambient", "compact", str(sid), "--apply"])
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert err.value.code == 2
    assert "APPLICATION REFUSÉE" in capsys.readouterr().out


def test_cli_rejects_unknown_argument(monkeypatch):
    from ambient import __main__ as cli

    monkeypatch.setattr(sys, "argv", ["ambient", "compact", "--bogus"])
    with pytest.raises(SystemExit):
        cli.main()
