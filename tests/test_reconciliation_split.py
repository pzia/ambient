"""#174 : la réconciliation audio est synchronisée lors des fusions et
scissions de sessions, dans la même transaction.

Scénario du ticket : après scission de deux extraits, la table assets et
ReconciliationState.assets doivent rester cohérents des deux côtés. Les
références ambiguës (des deux côtés de la coupure) sont refusées sans perte.
"""

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, audio, core, store
from ambient.reconciliation import (
    ReferenceInterval,
    get_state,
    save_state,
)

LEFT = "a" * 32
RIGHT = "b" * 32
P = "/api/v1/sessions"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()
    with TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    ) as c:
        yield c


def interval(start: int, end: int) -> ReferenceInterval:
    return ReferenceInterval(
        start_sample=start, end_sample=end, confidence=1.0, provenance="test"
    )


def make_pair_with_state() -> int:
    """Session avec deux assets audio et un état de réconciliation qui
    référence les deux (#174). Suit le pattern de test_session_journal.py.
    """
    with store.db(True) as d:
        sid = core.create(d)
    for i, (aid, word) in enumerate([(LEFT, "un"), (RIGHT, "deux")]):
        audio.save(bytes([0, i + 1]) * 16000, "mic", float(i), sid=sid, aid=aid)
        with store.db(True) as d:
            core.reconcile(d, sid, aid, "partial", word)
    with store.db(True) as d:
        state = get_state(d, sid)
        state.assets = {LEFT: interval(0, 16000), RIGHT: interval(16000, 32000)}
        save_state(d, state)
    return sid


def test_split_partitions_reconciliation_state(client):
    """Après scission, chaque session ne référence que ses propres assets."""
    sid = make_pair_with_state()
    response = client.post(f"{P}/{sid}/split", json={"pos": 3})
    assert response.status_code == 200
    new_sid = response.json()
    with store.db() as d:
        old_state = get_state(d, sid)
        new_state = get_state(d, new_sid)
        # L'ancienne session ne référence que l'asset resté
        assert set(old_state.assets) == {LEFT}
        # La nouvelle session référence l'asset déplacé
        assert set(new_state.assets) == {RIGHT}
        assert new_state.sid == new_sid
        # Cohérence avec la table assets
        db_assets_old = {
            r[0] for r in d.execute("select id from assets where sid=?", (sid,))
        }
        db_assets_new = {
            r[0] for r in d.execute("select id from assets where sid=?", (new_sid,))
        }
        assert set(old_state.assets) == db_assets_old
        assert set(new_state.assets) == db_assets_new


def test_split_via_api_reconciliation_coherent(client):
    """GET /reconciliation retourne des états cohérents des deux côtés."""
    sid = make_pair_with_state()
    response = client.post(f"{P}/{sid}/split", json={"pos": 3})
    assert response.status_code == 200
    new_sid = response.json()
    old_rec = client.get(f"{P}/{sid}/reconciliation").json()
    new_rec = client.get(f"{P}/{new_sid}/reconciliation").json()
    assert set(old_rec["assets"]) == {LEFT}
    assert set(new_rec["assets"]) == {RIGHT}


def test_split_ambiguous_references_refused(client):
    """Un run référençant les DEUX assets rend la scission ambiguë : refus
    sans perte (409), et l'état initial est intact (transaction annulée)."""
    sid = make_pair_with_state()
    with store.db(True) as d:
        from ambient.reconciliation import (
            EngineCapabilities,
            RecognitionRun,
            SampleRange,
            Segmentation,
        )

        state = get_state(d, sid)
        state.runs.append(
            RecognitionRun(
                id="run-ambiguous",
                sid=sid,
                engine="tiny",
                model="m",
                version="1",
                capabilities=EngineCapabilities(),
                input_assets=[LEFT, RIGHT],  # référence des DEUX côtés
                interval=interval(0, 32000),
                segmentation=Segmentation(
                    version=2,
                    input=SampleRange(start_sample=0, end_sample=32000),
                    fresh=SampleRange(start_sample=0, end_sample=32000),
                ),
                input_sha256="0" * 64,
                provenance="test",
            )
        )
        save_state(d, state)
    response = client.post(f"{P}/{sid}/split", json={"pos": 3})
    assert response.status_code == 409
    # L'état initial est intact (rollback atomique)
    with store.db() as d:
        state = get_state(d, sid)
        assert set(state.assets) == {LEFT, RIGHT}
        assert len(state.runs) == 1
        # La session n'a pas été divisée
        assert not d.execute(
            "select 1 from runtime where key like ?", (f"split:{sid}:%",)
        ).fetchone()


def test_merge_fuses_reconciliation_state(client):
    """La fusion concatène les états de réconciliation dans la cible."""
    with store.db(True) as d:
        sid1 = core.create(d, "A")
        sid2 = core.create(d, "B")
    audio.save(b"\x00\x01" * 16000, "mic", 0.0, sid=sid1, aid=LEFT)
    audio.save(b"\x00\x02" * 16000, "mic", 0.0, sid=sid2, aid=RIGHT)
    with store.db(True) as d:
        core.reconcile(d, sid1, LEFT, "partial", "un")
        core.reconcile(d, sid2, RIGHT, "partial", "deux")
        state1 = get_state(d, sid1)
        state1.assets = {LEFT: interval(0, 16000)}
        save_state(d, state1)
        state2 = get_state(d, sid2)
        state2.assets = {RIGHT: interval(0, 16000)}
        save_state(d, state2)
    response = client.post(f"{P}/{sid1}/merge", json={"source_sid": sid2})
    assert response.status_code == 200
    with store.db() as d:
        merged = get_state(d, sid1)
        assert set(merged.assets) == {LEFT, RIGHT}
        # L'état de la source est vidé
        source = get_state(d, sid2)
        assert source.assets == {}
