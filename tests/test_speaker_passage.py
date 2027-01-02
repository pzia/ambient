"""#235 : attribution des locuteurs au niveau du passage de texte.

MVP : prochain alias générique déterministe pour l'insertion d'un `@speakerN`
et désolidarisation (retrait tracé du label `@alias:` du texte, provenance
conservée dans ``ops`` avec ``origin='human'``).
"""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()
    access.issue()


@pytest.fixture
def client():
    return TestClient(
        api.app,
        base_url=api.URL,
        headers={"Authorization": "Bearer " + access.token()},
    )


def _session_with_text(d, text: str) -> int:
    sid = core.create(d)
    if text:
        core.change(d, sid, core.Edit(oid="t1", base=0, pos=0, before="", insert=text))
    return sid


def test_next_alias_deterministic():
    with store.db(True) as d:
        sid = _session_with_text(d, "@John: bonjour\n@speaker1: salut")
        assert core.next_speaker_alias(d, sid) == "speaker2"
        # Les alias de profils confirmés sont aussi évités
        core.confirm_speaker(d, sid, "speaker2")
        assert core.next_speaker_alias(d, sid) == "speaker3"


def test_detach_removes_label_and_traces():
    with store.db(True) as d:
        sid = _session_with_text(d, "@John: bonjour\nreste ici")
        removed = core.detach_speaker(d, sid, "john")
        assert removed == 1
        assert core.session(d, sid)["body"] == "bonjour\nreste ici"
        # Provenance : édition tracée dans ops avec origin human
        ops = d.execute(
            "select origin from ops where sid=? order by rev", (sid,)
        ).fetchall()
        assert ops[-1]["origin"] == "human"


def test_detach_all_occurrences_case_insensitive():
    with store.db(True) as d:
        sid = _session_with_text(d, "@John: un\nmilieu\n@john: deux")
        removed = core.detach_speaker(d, sid, "JOHN")
        assert removed == 2
        assert core.session(d, sid)["body"] == "un\nmilieu\ndeux"


def test_detach_single_line():
    with store.db(True) as d:
        sid = _session_with_text(d, "@John: un\n@John: deux")
        removed = core.detach_speaker(d, sid, "john", line=1)
        assert removed == 1
        assert core.session(d, sid)["body"] == "un\n@John: deux"


def test_detach_unknown_alias_404(client):
    with store.db(True) as d:
        sid = _session_with_text(d, "texte sans alias")
    assert client.delete(f"/api/v1/sessions/{sid}/speakers/john").status_code == 404


def test_next_alias_api(client):
    with store.db(True) as d:
        sid = _session_with_text(d, "")
    r = client.get(f"/api/v1/sessions/{sid}/speakers/next-alias")
    assert r.status_code == 200
    assert r.json() == {"alias": "speaker1"}


def test_detach_api(client):
    with store.db(True) as d:
        sid = _session_with_text(d, "@John: bonjour")
    r = client.delete(f"/api/v1/sessions/{sid}/speakers/john")
    assert r.status_code == 200
    assert r.json() == {"removed": 1}
    with store.db() as d:
        assert core.session(d, sid)["body"] == "bonjour"
