"""Tests des décorations éditeur (provenance visuelle)."""

import pytest

from ambient import core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()


def test_decorations_empty():
    with store.db(True) as d:
        sid = core.create(d)
        decs = core.decorations(d, sid)
        assert decs == []


def test_decorations_annotation():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="! Note importante\n"),
        )
        decs = core.decorations(d, sid)
        annotations = [x for x in decs if x["kind"] == "annotation"]
        assert len(annotations) == 1
        assert annotations[0]["start"] == 0
        assert annotations[0]["end"] == len("! Note importante")


def test_decorations_tag():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="Texte #suivi.des-actions\n"),
        )
        decs = core.decorations(d, sid)
        tags = [x for x in decs if x["kind"] == "tag"]
        assert len(tags) == 1
        assert tags[0]["start"] == 6
        assert tags[0]["end"] == 6 + len("#suivi.des-actions")


def test_decorations_speaker():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="@Amelie : Bonjour\n"),
        )
        decs = core.decorations(d, sid)
        speakers = [x for x in decs if x["kind"] == "speaker"]
        assert len(speakers) == 1
        assert speakers[0]["start"] == 0
        assert speakers[0]["end"] == len("@Amelie :")


def test_decorations_markdown_bold():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="Texte **important** ici\n"),
        )
        decs = core.decorations(d, sid)
        md = [x for x in decs if x["kind"] == "markdown_bold"]
        assert len(md) == 1
        assert md[0]["start"] == 6
        assert md[0]["end"] == 6 + len("**important**")


def test_decorations_markdown_heading():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="# Titre\n"),
        )
        decs = core.decorations(d, sid)
        md = [x for x in decs if x["kind"] == "markdown_heading"]
        assert len(md) == 1
        assert md[0]["start"] == 0
        assert md[0]["end"] == 2  # "# "


def test_decorations_provenance_human():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="Bonjour\n"),
            "human",
        )
        decs = core.decorations(d, sid)
        human = [x for x in decs if x["origin"] == "human" and x["kind"] == "human_correction"]
        assert len(human) >= 1


def test_decorations_provenance_append():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="audio:asset1", base=0, pos=0, before="", insert="Texte machine\n"),
            "append",
        )
        decs = core.decorations(d, sid)
        machine = [x for x in decs if x["origin"] == "append"]
        assert len(machine) >= 1
        assert machine[0]["kind"] == "machine_append"


def test_decorations_provenance_upgrade():
    with store.db(True) as d:
        sid = core.create(d)
        # D'abord un append
        core.change(
            d,
            sid,
            core.Edit(oid="audio:asset1", base=0, pos=0, before="", insert="Texte\n"),
            "append",
        )
        # Puis un upgrade (remplacement)
        core.change(
            d,
            sid,
            core.Edit(oid="audio:asset1:nano", base=1, pos=0, before="Texte", insert="Texte amélioré"),
            "upgrade",
        )
        decs = core.decorations(d, sid)
        upgrades = [x for x in decs if x["origin"] == "upgrade"]
        assert len(upgrades) >= 1
        assert upgrades[0]["kind"] == "machine_upgrade"


def test_decorations_remapping_after_edit():
    """Vérifie que les plages sont remappées après une édition."""
    with store.db(True) as d:
        sid = core.create(d)
        # Insert initial
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="Hello world\n"),
            "append",
        )
        # Edit qui insère au début
        core.change(
            d,
            sid,
            core.Edit(oid="2", base=1, pos=0, before="", insert="Hi "),
            "human",
        )
        decs = core.decorations(d, sid)
        # Le texte append initial devrait avoir été décalé de 3
        appends = [x for x in decs if x["origin"] == "append"]
        assert len(appends) >= 1
        # Le span append devrait commencer à position 3 (après "Hi ")
        assert appends[0]["start"] == 3


def test_transcript_includes_decorations():
    with store.db(True) as d:
        sid = core.create(d)
        core.change(
            d,
            sid,
            core.Edit(oid="1", base=0, pos=0, before="", insert="! Note #tag\n"),
        )
        t = core.transcript(d, sid)
        assert "decorations" in t
        assert isinstance(t["decorations"], list)
        kinds = {x["kind"] for x in t["decorations"]}
        assert "annotation" in kinds
        assert "tag" in kinds


def test_markdown_spans_various():
    body = "# Title\n**bold** and *italic* and `code`\n- item\n1. numbered\n> quote\n[link](http://x)\n"
    spans = core.markdown_spans(body)
    kinds = {s["kind"] for s in spans}
    assert "markdown_heading" in kinds
    assert "markdown_bold" in kinds
    assert "markdown_italic" in kinds
    assert "markdown_code" in kinds
    assert "markdown_bullet" in kinds
    assert "markdown_numbered" in kinds
    assert "markdown_quote" in kinds
    assert "markdown_link" in kinds
