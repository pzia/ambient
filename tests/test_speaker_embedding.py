"""#81 : empreintes vocales locales optionnelles.

Tests avec moteur simulé étiqueté (aucun modèle ni donnée privée en CI).
Couvre : consentement requis, stockage avec modèle versionné, mode dégradé
honnête sans backend, effacement (global/par alias), similarité et seuil,
priorité des décisions humaines.
"""

import json

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, speaker_embedding, store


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


def _make_asset(d, aid: str = "a" * 32) -> None:
    hot = store.root() / "hot"
    hot.mkdir(parents=True, exist_ok=True)
    (hot / aid).write_bytes(b"fake-wav-audio-" + aid.encode())
    row = d.execute("select id from sessions order by id limit 1").fetchone()
    sid = row[0] if row else core.create(d)
    d.execute("insert or replace into assets(id,sid,ms) values(?,?,1000)", (aid, sid))


def _profile_row(d, alias: str):
    return d.execute(
        "select embedding, embedding_model, name from speaker_profiles where alias=?",
        (alias,),
    ).fetchone()


def test_no_embedding_without_consent():
    with store.db(True) as d:
        sid = core.create(d)
        _make_asset(d)
        core.confirm_speaker(d, sid, "john", asset="a" * 32)
        assert _profile_row(d, "john")["embedding"] is None


def test_embedding_with_consent_and_simulated():
    with store.db(True) as d:
        sid = core.create(d)
        _make_asset(d)
        speaker_embedding.set_consent(d, True)
        speaker_embedding.set_simulated_enabled(d, True)
        core.confirm_speaker(d, sid, "john", asset="a" * 32)
        row = _profile_row(d, "john")
        assert row["embedding"] is not None
        assert row["embedding_model"] == "simulated-v1:1"
        vector = json.loads(row["embedding"])
        assert len(vector) == speaker_embedding.VECTOR_DIM


def test_no_embedding_without_simulated_backend():
    # Consentement donné mais backend sherpa stub indisponible → None
    # (mode dégradé honnête, #81 phase 1).
    with store.db(True) as d:
        sid = core.create(d)
        _make_asset(d)
        speaker_embedding.set_consent(d, True)
        core.confirm_speaker(d, sid, "john", asset="a" * 32)
        assert _profile_row(d, "john")["embedding"] is None


def test_erase_embeddings_global_and_by_alias():
    with store.db(True) as d:
        sid = core.create(d)
        _make_asset(d)
        speaker_embedding.set_consent(d, True)
        speaker_embedding.set_simulated_enabled(d, True)
        core.confirm_speaker(d, sid, "john", asset="a" * 32)
        core.confirm_speaker(d, sid, "alice", asset="a" * 32)
        assert speaker_embedding.erase_embeddings(d, "john") == 1
        assert speaker_embedding.load_embedding(d, "john") is None
        assert speaker_embedding.load_embedding(d, "alice") is not None
        assert speaker_embedding.erase_embeddings(d) == 1
        assert speaker_embedding.load_embedding(d, "alice") is None


def test_similarity_threshold_and_unknown():
    with store.db(True) as d:
        a = speaker_embedding._simulated_embedding(b"audio-a")
        b = speaker_embedding._simulated_embedding(b"audio-a")
        c = speaker_embedding._simulated_embedding(b"audio-b")
        assert speaker_embedding.cosine_similarity(a["vector"], b["vector"]) == (
            pytest.approx(1.0)
        )
        assert speaker_embedding.is_known(d, a["vector"], b["vector"]) is True
        # Seuil borné entre 0 et 1 ; seuil 0 → tout est « connu »
        speaker_embedding.set_threshold(d, 1.1)
        assert speaker_embedding.threshold(d) == 1.0
        speaker_embedding.set_threshold(d, 0.0)
        assert speaker_embedding.is_known(d, a["vector"], c["vector"]) is True
        # Seuil 1.0 : seuls des embeddings identiques sont connus
        speaker_embedding.set_threshold(d, 1.0)
        assert speaker_embedding.is_known(d, a["vector"], c["vector"]) is not True


def test_human_confirmation_preserved():
    # Priorité des décisions humaines (#81) : une confirmation manuelle
    # ultérieure sans asset ne touche pas l'embedding stocké.
    with store.db(True) as d:
        sid = core.create(d)
        _make_asset(d)
        speaker_embedding.set_consent(d, True)
        speaker_embedding.set_simulated_enabled(d, True)
        core.confirm_speaker(d, sid, "john", asset="a" * 32)
        before = speaker_embedding.load_embedding(d, "john")
        assert before is not None
        core.confirm_speaker(d, sid, "john", name="Jean")
        assert speaker_embedding.load_embedding(d, "john") == before
        assert _profile_row(d, "john")["name"] == "Jean"


def test_consent_and_erase_api(client):
    assert client.get("/api/v1/speakers/embedding/consent").json() == {
        "granted": False
    }
    r = client.put("/api/v1/speakers/embedding/consent", json={"granted": True})
    assert r.json() == {"granted": True}
    assert client.get("/api/v1/speakers/embedding/consent").json() == {
        "granted": True
    }
    with store.db(True) as d:
        sid = core.create(d)
        _make_asset(d)
        speaker_embedding.set_simulated_enabled(d, True)
        core.confirm_speaker(d, sid, "john", asset="a" * 32)
    r = client.delete("/api/v1/speakers/embeddings")
    assert r.status_code == 200
    assert r.json()["erased"] == 1
