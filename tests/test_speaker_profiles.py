"""Tests pour les profils vocaux enrichis (#30).

Les embeddings sherpa-onnx sont optionnels : si la lib ou le modèle est absent,
les embeddings sont None (non validé). La gestion des labels, conflits et
réassignations avec provenance est testée indépendamment.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def make_session(title="Session", body="@Amelie : Bonjour\n@Jean : Au revoir"):
    with store.db(True) as d:
        sid = core.create(d, title)
        if body:
            core.change(
                d, sid, core.Edit(oid=f"init-{uuid.uuid4().hex}", base=0, pos=0, before="", insert=body)
            )
        return sid


def make_asset(sid, aid=None):
    aid = aid or uuid.uuid4().hex
    with store.db(True) as d:
        d.execute(
            "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
            (aid, sid, "mic", 0, 1000, "x" * 64),
        )
    return aid


def test_confirm_speaker_creates_profile():
    sid = make_session()
    with store.db(True) as d:
        pid = core.confirm_speaker(d, sid, "Amelie", name="Amélie")
        profile = core.speaker_profile(d, "amelie")
        assert profile is not None
        assert profile["id"] == pid
        assert profile["alias"] == "amelie"
        assert profile["name"] == "Amélie"


def test_confirm_speaker_updates_name():
    sid = make_session()
    with store.db(True) as d:
        pid = core.confirm_speaker(d, sid, "amelie", name="Amelie")
        pid2 = core.confirm_speaker(d, sid, "amelie", name="Amélie")
        assert pid == pid2
        profile = core.speaker_profile(d, "amelie")
        assert profile["name"] == "Amélie"


def test_confirm_speaker_with_asset_creates_assignment():
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        core.confirm_speaker(d, sid, "amelie", asset=aid, origin="manual")
        assignments = core.speaker_assignments(d, sid)
        assert len(assignments) == 1
        assert assignments[0]["asset"] == aid
        assert assignments[0]["alias"] == "amelie"
        assert assignments[0]["origin"] == "manual"


def test_detect_conflicts_unassigned_label():
    sid = make_session(body="@Amelie : Bonjour\n@Inconnu : Salut")
    with store.db(True) as d:
        # Amelie est assignée, Inconnu ne l'est pas
        core.confirm_speaker(d, sid, "amelie")
        conflicts = core.detect_speaker_conflicts(d, sid)
        unassigned = [c for c in conflicts if c["type"] == "unassigned_label"]
        assert len(unassigned) == 1
        assert unassigned[0]["alias"] == "inconnu"


def test_detect_conflicts_multiple_profiles():
    sid = make_session()
    aid1 = make_asset(sid)
    aid2 = make_asset(sid)
    with store.db(True) as d:
        # Deux profils différents pour le même alias via réassignation
        core.confirm_speaker(d, sid, "amelie", asset=aid1)
        # Crée un second profil avec le même alias mais un id différent
        # (simule un conflit : même label, profils différents)
        d.execute(
            "insert into speaker_profiles(alias,name,created,updated) values(?,?,?,?)",
            ("amelie2", "Amelie 2", 1000, 1000),
        )
        pid2 = d.execute("select id from speaker_profiles where alias='amelie2'").fetchone()[0]
        d.execute(
            "insert into speaker_assignments(sid,asset,alias,profile_id,origin,provenance,created) values(?,?,?,?,?,?,?)",
            (sid, aid2, "amelie", pid2, "model", "auto", 2000),
        )
        conflicts = core.detect_speaker_conflicts(d, sid)
        multi = [c for c in conflicts if c["type"] == "multiple_profiles"]
        assert len(multi) == 1
        assert multi[0]["alias"] == "amelie"


def test_reassign_speaker_preserves_provenance():
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        # Assignation initiale
        pid1 = core.confirm_speaker(d, sid, "amelie", asset=aid, origin="manual")
        # Réassignation
        pid2 = core.reassign_speaker(d, sid, aid, "nathalie")
        assert pid2 != pid1
        assignments = core.speaker_assignments(d, sid)
        assert len(assignments) == 2
        # Les deux assignations sont conservées (audit)
        aliases = [a["alias"] for a in assignments]
        assert "amelie" in aliases
        assert "nathalie" in aliases
        # La réassignation a origin="reassigned"
        reassign = [a for a in assignments if a["origin"] == "reassigned"]
        assert len(reassign) == 1


def test_reassign_speaker_rejects_unknown_asset():
    sid = make_session()
    with store.db(True) as d:
        with pytest.raises(KeyError):
            core.reassign_speaker(d, sid, "unknown", "newalias")


def test_sherpa_onnx_optional():
    """Vérifie que sherpa-onnx est optionnel (pas d'import bloquant)."""
    # Le module doit s'importer même sans sherpa-onnx
    assert hasattr(core, "SHERPA_AVAILABLE")
    # compute_embedding retourne None si sherpa-onnx absent
    result = core.compute_embedding(None)
    if not core.SHERPA_AVAILABLE:
        assert result is None


# --- Tests API ---


def test_api_confirm_speaker():
    c = client()
    sid = make_session()
    r = c.post(
        f"/api/v1/sessions/{sid}/speakers/confirm",
        json={"alias": "Amelie", "name": "Amélie"},
    )
    assert r.status_code == 200
    assert r.json() > 0


def test_api_confirm_speaker_empty_alias():
    c = client()
    sid = make_session()
    r = c.post(
        f"/api/v1/sessions/{sid}/speakers/confirm",
        json={"alias": ""},
    )
    assert r.status_code == 400


def test_api_speaker_conflicts():
    c = client()
    sid = make_session(body="@Amelie : Bonjour\n@Inconnu : Salut")
    with store.db(True) as d:
        core.confirm_speaker(d, sid, "amelie")
    r = c.get(f"/api/v1/sessions/{sid}/speakers/conflicts")
    assert r.status_code == 200
    conflicts = r.json()
    unassigned = [c for c in conflicts if c["type"] == "unassigned_label"]
    assert len(unassigned) == 1


def test_api_reassign_speaker():
    c = client()
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        core.confirm_speaker(d, sid, "amelie", asset=aid)
    r = c.post(
        f"/api/v1/sessions/{sid}/speakers/reassign",
        json={"asset": aid, "new_alias": "nathalie"},
    )
    assert r.status_code == 200
    assert r.json() > 0


def test_api_reassign_speaker_not_found():
    c = client()
    sid = make_session()
    r = c.post(
        f"/api/v1/sessions/{sid}/speakers/reassign",
        json={"asset": "unknown", "new_alias": "nathalie"},
    )
    assert r.status_code == 404


def test_api_speaker_assignments():
    c = client()
    sid = make_session()
    aid = make_asset(sid)
    with store.db(True) as d:
        core.confirm_speaker(d, sid, "amelie", asset=aid)
    r = c.get(f"/api/v1/sessions/{sid}/speakers/assignments")
    assert r.status_code == 200
    assignments = r.json()
    assert len(assignments) == 1
    assert assignments[0]["alias"] == "amelie"
