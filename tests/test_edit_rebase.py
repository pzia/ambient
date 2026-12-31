"""Tests du rebase des éditions humaines à travers les opérations machine
non chevauchantes (#113).

Couvre le cas live principal : l'utilisateur corrige une phrase pendant que
la transcription machine append en queue ou upgrade une zone non chevauchante.
Seuls les chevauchements réels déclenchent Conflict. Idempotence après rebase.
"""

import pytest

from ambient import core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def test_rebase_across_tail_append():
    """Append machine en queue pendant l'édition d'une phrase en amont."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour le monde"))
        core.change(d, sid, core.Edit(oid="m1", base=1, pos=16, before="", insert=" !"), origin="append")
        core.change(d, sid, core.Edit(oid="u1", base=1, pos=11, before="monde", insert="univers"))
        assert core.session(d, sid)["body"] == "Bonjour le univers !"


def test_rebase_across_preceding_upgrade():
    """Upgrade machine avant la zone éditée : la position est rebasée."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour le monde"))
        core.change(d, sid, core.Edit(oid="m1", base=1, pos=0, before="Bonjour", insert="Salut"), origin="upgrade")
        core.change(d, sid, core.Edit(oid="u1", base=1, pos=11, before="monde", insert="univers"))
        assert core.session(d, sid)["body"] == "Salut le univers"


def test_conflict_on_real_machine_overlap():
    """Un upgrade machine qui chevauche la correction humaine → Conflict."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour le monde"))
        core.change(d, sid, core.Edit(oid="m1", base=1, pos=8, before="le monde", insert="l'univers"), origin="upgrade")
        with pytest.raises(core.Conflict):
            core.change(d, sid, core.Edit(oid="u1", base=1, pos=11, before="monde", insert="univers"))


def test_idempotent_after_rebase():
    """Un retry identique après rebase retourne la même révision, sans doublon."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour le monde"))
        core.change(d, sid, core.Edit(oid="m1", base=1, pos=0, before="Bonjour", insert="Salut"), origin="upgrade")
        e = core.Edit(oid="u1", base=1, pos=11, before="monde", insert="univers")
        rev1 = core.change(d, sid, e)
        rev2 = core.change(d, sid, e)
        assert rev2 == rev1
        assert core.session(d, sid)["body"] == "Salut le univers"


def test_edit_at_end_during_append():
    """Édition en fin pendant un append : pas de texte fantôme ni duplication."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour"))
        core.change(d, sid, core.Edit(oid="m1", base=1, pos=7, before="", insert=" monde"), origin="append")
        core.change(d, sid, core.Edit(oid="u1", base=1, pos=7, before="", insert=" !"))
        assert core.session(d, sid)["body"] == "Bonjour monde !"


def test_rebase_unicode_crlf_multiline():
    """Rebase avec Unicode, CRLF et document multiligne."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="é🙂\r\nligne2\r\nfin"))
        core.change(d, sid, core.Edit(oid="m1", base=1, pos=0, before="é🙂", insert="😀"), origin="upgrade")
        core.change(d, sid, core.Edit(oid="u1", base=1, pos=4, before="ligne2", insert="LIGNE2"))
        assert core.session(d, sid)["body"] == "😀\r\nLIGNE2\r\nfin"


def test_double_human_submission_conflict():
    """Deux soumissions humaines identiques (oid différent) → Conflict."""
    with store.db(True) as d:
        sid = core.create(d)
        core.change(d, sid, core.Edit(oid="init", base=0, pos=0, before="", insert="Bonjour"))
        core.change(d, sid, core.Edit(oid="u1", base=1, pos=0, before="Bonjour", insert="Salut"))
        with pytest.raises(core.Conflict):
            core.change(d, sid, core.Edit(oid="u2", base=1, pos=0, before="Bonjour", insert="Salut"))
