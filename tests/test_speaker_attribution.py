"""#235 phase 2 : attribution automatique de locuteurs au passage.

Tests avec moteur simulé étiqueté (#81). Couvre : repli générique honnête,
reconnaissance avec consentement, repli quand non reconnu, exclusion des
lignes déjà labélisées, accept (insertion tracée) et reject (plus proposé).
"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, speaker_attribution, speaker_embedding, store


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


def _session_with_audio_text(d, asset: str, text: str) -> int:
    """Session avec un asset audio et un texte appendé depuis cet asset."""
    hot = store.root() / "hot"
    hot.mkdir(parents=True, exist_ok=True)
    (hot / asset).write_bytes(b"fake-wav-" + asset.encode())
    sid = core.create(d)
    d.execute("insert into assets(id,sid,ms) values(?,?,1000)", (asset, sid))
    core.change(
        d,
        sid,
        core.Edit(oid=f"audio:{asset}", base=0, pos=0, before="", insert=text),
        origin="append",
    )
    return sid


def _add_profile_with_embedding(d, alias: str, pcm: bytes) -> None:
    emb = speaker_embedding.compute_embedding(pcm, simulated=True)
    now = time.time()
    d.execute(
        "insert into speaker_profiles(alias,name,embedding,embedding_model,created,updated) values(?,?,?,?,?,?)",
        (alias, alias, json.dumps(emb["vector"]).encode(), "simulated-v1:1", now, now),
    )


def test_fallback_generic_without_consent():
    with store.db(True) as d:
        sid = _session_with_audio_text(d, "a" * 32, "bonjour le monde")
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        assert len(suggestions) == 1
        s = suggestions[0]
        assert s["suggested_alias"] == "speaker1"
        assert s["reason"] == "unrecognized"
        assert s["asset"] == "a" * 32  # asset identifié via la provenance


def test_recognized_speaker_with_consent():
    with store.db(True) as d:
        asset = "b" * 32
        sid = _session_with_audio_text(d, asset, "bonjour le monde")
        speaker_embedding.set_consent(d, True)
        speaker_embedding.set_simulated_enabled(d, True)
        pcm = (store.root() / "hot" / asset).read_bytes()
        _add_profile_with_embedding(d, "john", pcm)
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        assert len(suggestions) == 1
        s = suggestions[0]
        assert s["suggested_alias"] == "john"
        assert s["reason"] == "recognized"
        assert s["profile_id"] is not None


def test_unrecognized_falls_back_to_generic():
    with store.db(True) as d:
        asset = "c" * 32
        sid = _session_with_audio_text(d, asset, "bonjour")
        speaker_embedding.set_consent(d, True)
        speaker_embedding.set_simulated_enabled(d, True)
        speaker_embedding.set_threshold(d, 1.0)  # seule une identité parfaite reconnaît
        _add_profile_with_embedding(d, "alice", b"autres-octets")
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        assert len(suggestions) == 1
        assert suggestions[0]["suggested_alias"] == "speaker1"
        assert suggestions[0]["reason"] == "unrecognized"


def test_lines_with_label_excluded():
    with store.db(True) as d:
        sid = _session_with_audio_text(d, "d" * 32, "@John: bonjour\nmonde")
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        # Seule la ligne 2 « monde » est candidate (ligne 1 a un label @)
        assert len(suggestions) == 1
        assert suggestions[0]["line"] == 2


def test_accept_inserts_alias_and_traces():
    with store.db(True) as d:
        sid = _session_with_audio_text(d, "e" * 32, "bonjour le monde")
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        key = suggestions[0]["key"]
        rev = speaker_attribution.accept_attribution(d, sid, key, "speaker1")
        assert rev == 2
        assert core.session(d, sid)["body"] == "@speaker1: bonjour le monde"
        # Proposition acceptée : plus proposée
        assert speaker_attribution.suggest_attributions(d, sid) == []
        # Provenance tracée
        op = d.execute(
            "select origin from ops where sid=? order by rev desc limit 1", (sid,)
        ).fetchone()
        assert op["origin"] == "human"


def test_reject_removes_proposal():
    with store.db(True) as d:
        sid = _session_with_audio_text(d, "f" * 32, "bonjour")
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        key = suggestions[0]["key"]
        speaker_attribution.reject_attribution(d, sid, key)
        assert speaker_attribution.suggest_attributions(d, sid) == []
        # Un rejet ne modifie pas le texte
        assert core.session(d, sid)["body"] == "bonjour"


def test_accept_rejected_404(client):
    with store.db(True) as d:
        sid = _session_with_audio_text(d, "0" * 32, "bonjour")
        suggestions = speaker_attribution.suggest_attributions(d, sid)
        key = suggestions[0]["key"]
    r = client.post(f"/api/v1/sessions/{sid}/speakers/attributions/{key}/reject")
    assert r.status_code == 200
    r = client.post(
        f"/api/v1/sessions/{sid}/speakers/attributions/{key}/accept",
        json={"alias": "speaker1"},
    )
    assert r.status_code == 404


def test_state_isolation_between_sessions():
    """Un rejet dans une session ne doit pas masquer la proposition dans une
    autre session avec le même texte (état persisté par session)."""
    with store.db(True) as d:
        sid1 = _session_with_audio_text(d, "2" * 32, "même texte")
        sid2 = _session_with_audio_text(d, "3" * 32, "même texte")
        sug1 = speaker_attribution.suggest_attributions(d, sid1)
        key = sug1[0]["key"]
        speaker_attribution.reject_attribution(d, sid1, key)
        assert speaker_attribution.suggest_attributions(d, sid1) == []
        # L'autre session propose toujours la même ligne
        sug2 = speaker_attribution.suggest_attributions(d, sid2)
        assert len(sug2) == 1
        assert sug2[0]["key"] == key


def test_attributions_api(client):
    with store.db(True) as d:
        sid = _session_with_audio_text(d, "1" * 32, "bonjour")
    r = client.get(f"/api/v1/sessions/{sid}/speakers/attributions")
    assert r.status_code == 200
    suggestions = r.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["suggested_alias"] == "speaker1"
