"""#180 phase 1 : socle de file orchestrée — dépendances entre étapes,
états, reprise, retry borné, idempotence, obsolescence. Handlers injectés,
aucun réseau."""

import time

import pytest
from fastapi.testclient import TestClient

from ambient import access, api, core, pipeline, store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    access.issue()
    pipeline.HANDLERS.clear()
    yield
    pipeline.HANDLERS.clear()


def client():
    return TestClient(
        api.app, base_url=api.URL, headers={"Authorization": "Bearer " + access.token()}
    )


def make_session(d, title="Session"):
    return core.create(d, title)


def steps():
    return [
        pipeline.PipelineStep(key="stt", kind="stt", config={"profile": "turbo"}),
        pipeline.PipelineStep(key="llm", kind="llm", depends_on=["stt"]),
        pipeline.PipelineStep(key="export", kind="export", depends_on=["llm"]),
    ]


def states_by_key(d, sid):
    return {s.key: s for s in pipeline.pipeline_status(d, sid)}


def test_define_and_initial_states():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, steps())
        pipeline.enqueue_ready(d, sid)
        states = states_by_key(d, sid)
        assert states["stt"].state == "pending"
        assert states["llm"].state == "waiting"  # dépend de stt
        assert states["export"].state == "waiting"  # dépend de llm


def test_dependencies_unlock_sequentially():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, steps())
        pipeline.enqueue_ready(d, sid)
    # Handler factice pour l'étape stt
    pipeline.register_handler("stt", lambda sid, step: {"text": "bonjour"})
    pipeline.step(time.time())
    with store.db() as d:
        states = states_by_key(d, sid)
        assert states["stt"].state == "completed"
        assert states["stt"].result["result"] == {"text": "bonjour"}
        assert states["llm"].state == "pending"  # débloquée
        assert states["export"].state == "waiting"
    # Exécute llm puis export
    pipeline.register_handler("llm", lambda sid, step: {"resume": "oui"})
    pipeline.register_handler("export", lambda sid, step: {"path": "/tmp/x.txt"})
    pipeline.step(time.time())
    pipeline.step(time.time())
    with store.db() as d:
        states = states_by_key(d, sid)
        assert states["llm"].state == "completed"
        assert states["export"].state == "completed"


def test_define_refuses_active_pipeline():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, steps())
        pipeline.enqueue_ready(d, sid)
        with pytest.raises(ValueError, match="pipeline actif"):
            pipeline.define_pipeline(d, sid, steps())
        # Clés dupliquées / dépendances inconnues refusées
        with pytest.raises(ValueError, match="dupliquées"):
            pipeline.define_pipeline(
                d,
                sid,
                [
                    pipeline.PipelineStep(key="a", kind="stt"),
                    pipeline.PipelineStep(key="a", kind="stt"),
                ],
            )
        with pytest.raises(ValueError, match="Dépendances inconnues"):
            pipeline.define_pipeline(
                d, sid, [pipeline.PipelineStep(key="a", kind="stt", depends_on=["zz"])]
            )


def test_cancel_and_blocked_dependency():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, steps())
        pipeline.enqueue_ready(d, sid)
        assert pipeline.cancel_step(d, sid, "stt") is True
        states = states_by_key(d, sid)
        assert states["stt"].state == "cancelled"
        assert states["llm"].state == "blocked"  # dépendance annulée
        assert states["export"].state == "waiting"  # dépend de llm (pas terminée)
        # Annulation d'une étape déjà terminée refusée
        assert pipeline.cancel_step(d, sid, "stt") is False


def test_retry_cancelled_step():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, steps())
        pipeline.enqueue_ready(d, sid)
        pipeline.cancel_step(d, sid, "stt")
        assert pipeline.retry_step(d, sid, "stt") is True
        states = states_by_key(d, sid)
        assert states["stt"].state == "pending"  # de nouveau en file
        # Retry d'une étape active refusé
        assert pipeline.retry_step(d, sid, "stt") is False


def test_retry_bounded_then_failed():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(
            d, sid, [pipeline.PipelineStep(key="stt", kind="stt")]
        )
        pipeline.enqueue_ready(d, sid)
    pipeline.register_handler("stt", lambda sid, step: None)  # échec
    for _ in range(pipeline.MAX_TRIES + 2):
        pipeline.step(time.time())
        # Avance le backoff pour permettre le retry suivant
        with store.db(True) as d:
            d.execute("update requests set due=0 where kind='pipeline'")
    with store.db() as d:
        states = states_by_key(d, sid)
        assert states["stt"].state == "failed"
        assert states["stt"].tries >= pipeline.MAX_TRIES


def test_stale_after_session_change():
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, steps())
        pipeline.enqueue_ready(d, sid)
        # Modifie la session : la rev change → étapes obsolètes
        core.change(
            d, sid, core.Edit(oid="e1", base=0, pos=0, before="", insert="modifié")
        )
    pipeline.step(time.time())
    with store.db() as d:
        states = states_by_key(d, sid)
        assert states["stt"].state == "stale"
        assert states["llm"].state == "stale"
        assert states["export"].state == "stale"


def test_resume_after_interruption():
    """Une étape en file avec tries>0 (interruption simulée) est reprise."""
    with store.db(True) as d:
        sid = make_session(d)
        pipeline.define_pipeline(d, sid, [pipeline.PipelineStep(key="stt", kind="stt")])
        pipeline.enqueue_ready(d, sid)
        # Simule une interruption : tries incrémenté, backoff passé
        d.execute(
            "update requests set tries=1,due=? where kind='pipeline'", (time.time() - 1,)
        )
    pipeline.register_handler("stt", lambda sid, step: {"ok": True})
    pipeline.step(time.time())
    with store.db() as d:
        states = states_by_key(d, sid)
        assert states["stt"].state == "completed"


def test_api_pipeline_crud():
    c = client()
    with store.db(True) as d:
        sid = make_session(d)
    # Définition via l'API
    response = c.post(
        f"/api/v1/sessions/{sid}/pipeline",
        json={"steps": [s.model_dump() for s in steps()]},
    )
    assert response.status_code == 200
    data = {s["key"]: s["state"] for s in response.json()}
    assert data == {"stt": "pending", "llm": "waiting", "export": "waiting"}
    # Lecture de l'état
    data = {s["key"]: s["state"] for s in c.get(f"/api/v1/sessions/{sid}/pipeline").json()}
    assert data["stt"] == "pending"
    # Annulation via l'API
    response = c.post(f"/api/v1/sessions/{sid}/pipeline/stt/cancel")
    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"
    # Retry via l'API
    response = c.post(f"/api/v1/sessions/{sid}/pipeline/stt/retry")
    assert response.status_code == 200
    assert response.json()["state"] == "pending"
    # Session inconnue → 404
    assert c.get("/api/v1/sessions/9999/pipeline").status_code == 404
    assert (
        c.post(
            "/api/v1/sessions/9999/pipeline", json={"steps": [s.model_dump() for s in steps()]}
        ).status_code
        == 404
    )
    # Annulation d'une étape absente → 409
    assert c.post(f"/api/v1/sessions/{sid}/pipeline/inconnu/cancel").status_code == 409
