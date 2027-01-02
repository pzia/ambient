"""#254 : routes des sessions (transcript, réconciliation, titre, documents,
éléments tracés SSE et pipeline orchestré)."""

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import analysis as analysis_mod
from .. import api_models, core
from .. import pipeline as pipeline_mod
from ..reconciliation import ReconciliationState
from ..reconciliation import get_state as get_reconciliation_state
from ..store import db, rows

router = APIRouter(prefix="/api/v1")


@router.get("/sessions")
def listing(q: str = "", offset: int = 0) -> list[api_models.SessionSummary]:
    sql = "select id,title,rev,pin,active,created from sessions"
    params = []
    if q:
        sql += " where id in (select rowid from search where search match ?)"
        params.append('"' + q.replace('"', '""') + '"')
    with db() as d:
        items = rows(
            d, sql + " order by id desc limit 100 offset ?", *params, max(offset, 0)
        )
        # #115 phase 1 : expose l'état ouvert/fermé de la cible d'acquisition.
        target = core.current_target(d)
        open_sid = target["sid"] if target else None
        for item in items:
            item["is_open"] = item["id"] == open_sid
        return items


@router.post("/sessions")
def new() -> int:
    with db(True) as d:
        return core.create(d)


class MergeRequest(BaseModel):
    source_sid: int


class SplitRequest(BaseModel):
    pos: int


@router.post("/sessions/{sid}/merge")
def merge(sid: int, req: MergeRequest) -> int:
    with db(True) as d:
        try:
            return core.merge(d, sid, req.source_sid)
        except core.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError:
            raise HTTPException(404) from None


@router.post("/sessions/{sid}/split")
def split(sid: int, req: SplitRequest) -> int:
    with db(True) as d:
        try:
            return core.split(d, sid, req.pos)
        except core.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError:
            raise HTTPException(404) from None


@router.post("/sessions/{sid}/continue")
def continue_session(sid: int) -> int:
    with db(True) as d:
        try:
            return core.continue_session(d, sid)
        except core.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError:
            raise HTTPException(404) from None


@router.get("/sessions/{sid}")
def get(sid: int) -> api_models.Transcript:
    with db() as d:
        return core.transcript(d, sid)


# #198 : decorations légères pour le rafraîchissement dynamique de la
# coloration syntaxique sans recharger tout le transcript.
@router.get(
    "/sessions/{sid}/decorations",
    response_model=list[api_models.Decoration],
)
def get_decorations(sid: int) -> list[api_models.Decoration]:
    with db() as d:
        core.session(d, sid)  # KeyError → 404 via handler
        return [
            api_models.Decoration(**dec) for dec in core.decorations(d, sid)
        ]


@router.get("/sessions/{sid}/reconciliation", response_model=ReconciliationState)
def reconciliation_state(sid: int) -> ReconciliationState:
    with db() as d:
        if not d.execute("select 1 from sessions where id=?", (sid,)).fetchone():
            raise KeyError(sid)
        return get_reconciliation_state(d, sid)


# --- #115 phase 1 : état ouvert/fermé de la cible d'acquisition ---
@router.post("/sessions/{sid}/open", response_model=api_models.SessionTargetResponse)
def open_session_target(sid: int) -> api_models.SessionTargetResponse:
    """Ouvre ``sid`` comme UNIQUE cible d'acquisition (ferme les autres)."""
    with db(True) as d:
        try:
            target = core.open_target(d, sid)
        except KeyError:
            raise HTTPException(404) from None
        return api_models.SessionTargetResponse(
            sid=sid, is_open=True, rev=target["rev"], since=target["since"]
        )


@router.post("/sessions/{sid}/close", response_model=api_models.SessionTargetResponse)
def close_session_target(sid: int) -> api_models.SessionTargetResponse:
    """Ferme ``sid`` si c'est la cible d'acquisition ouverte."""
    with db(True) as d:
        core.session(d, sid)  # KeyError → 404 via handler
        core.close_target(d, sid)
        return api_models.SessionTargetResponse(sid=sid, is_open=False)


@router.get("/target", response_model=api_models.SessionTargetResponse)
def current_session_target() -> api_models.SessionTargetResponse:
    """#115 : la cible d'acquisition actuellement ouverte (sid=null si aucune)."""
    with db() as d:
        target = core.current_target(d)
        if target is None:
            return api_models.SessionTargetResponse(sid=None, is_open=False)
        return api_models.SessionTargetResponse(
            sid=target["sid"], is_open=True, rev=target["rev"], since=target["since"]
        )


@router.put("/sessions/{sid}/pin")
def pin(sid: int, value: bool) -> bool:
    with db(True) as d:
        core.session(d, sid)
        d.execute("update sessions set pin=? where id=?", (value, sid))
    return value


class RenameRequest(BaseModel):
    title: str


@router.put("/sessions/{sid}/title")
def rename_session(sid: int, req: RenameRequest) -> api_models.SessionTitleResponse:
    """#115 : renommage manuel (titre seul, body/rev intacts)."""
    with db(True) as d:
        try:
            title = core.rename(d, sid, req.title)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return api_models.SessionTitleResponse(id=sid, title=title)


@router.get("/sessions/{sid}/title/suggest")
def suggest_session_title(sid: int) -> api_models.SessionTitleSuggestResponse:
    """#187 : proposition de titre locale (template), sans mutation ni appel
    distant. Ne modifie jamais le titre confirmé."""
    with db() as d:
        try:
            s = core.session(d, sid)
        except KeyError:
            raise HTTPException(404, "Session introuvable") from None
        return api_models.SessionTitleSuggestResponse(
            id=sid, title=core.suggest_title(s["body"] or "")
        )


@router.get("/sessions/{sid}/documents")
def documents(sid: int) -> list[api_models.DocumentVersion]:
    with db() as d:
        return rows(
            d, "select * from documents where sid=? order by rev desc limit 50", sid
        )


# --- #31 : génération d'un document depuis un template validé ---
@router.post(
    "/sessions/{sid}/documents/generate",
    response_model=analysis_mod.GeneratedDocument,
)
def generate_session_document(
    sid: int, req: analysis_mod.DocumentGenerateRequest
) -> analysis_mod.GeneratedDocument:
    """Génère un document traçable depuis un template validé et un provider
    consenti. Le transcript canonique n'est jamais modifié."""
    with db(True) as d:
        try:
            return analysis_mod.generate_document(d, sid, req)
        except KeyError:
            raise HTTPException(404) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None


@router.post("/sessions/{sid}/operations")
def edit(sid: int, e: core.Edit) -> int:
    try:
        with db(True) as d:
            return core.change(d, sid, e)
    except core.Conflict:
        raise HTTPException(409, "Révision concurrente") from None


def changes(sid, after) -> list[api_models.OperationEvent]:
    with db() as d:
        return [
            api_models.OperationEvent(**row)
            for row in rows(
                d,
                "select rev,origin,payload from ops where sid=? and rev>? order by rev limit 128",
                sid,
                after,
            )
        ]


@router.get(
    "/sessions/{sid}/events",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}
    },
)
async def events(sid: int, request: Request, after: int = 0) -> StreamingResponse:
    async def feed(cursor):
        while True:
            for op in await asyncio.to_thread(changes, sid, cursor):
                cursor = op.rev
                yield f"id: {cursor}\ndata: {json.dumps(op.model_dump(mode='json'))}\n\n"
            yield ": ping\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(
        feed(int(request.headers.get("last-event-id", after))),
        media_type="text/event-stream",
    )


# --- #180 phase 1 : file orchestrée de pipeline (socle) ---
@router.post(
    "/sessions/{sid}/pipeline",
    response_model=list[pipeline_mod.PipelineStepState],
)
def define_session_pipeline(
    sid: int, req: pipeline_mod.PipelineDefineRequest
) -> list[pipeline_mod.PipelineStepState]:
    """Snapshotte la définition du pipeline (étapes + dépendances) et
    enfile les étapes sans dépendances. Refuse de remplacer un pipeline
    actif (409)."""
    with db(True) as d:
        try:
            pipeline_mod.define_pipeline(d, sid, req.steps)
        except KeyError:
            raise HTTPException(404) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None
        pipeline_mod.enqueue_ready(d, sid)
        return pipeline_mod.pipeline_status(d, sid)


@router.get(
    "/sessions/{sid}/pipeline",
    response_model=list[pipeline_mod.PipelineStepState],
)
def get_session_pipeline(sid: int) -> list[pipeline_mod.PipelineStepState]:
    with db() as d:
        if not d.execute("select 1 from sessions where id=?", (sid,)).fetchone():
            raise HTTPException(404)
        return pipeline_mod.pipeline_status(d, sid)


@router.post(
    "/sessions/{sid}/pipeline/{step_key}/cancel",
    response_model=pipeline_mod.PipelineStepState,
)
def cancel_pipeline_step(sid: int, step_key: str) -> pipeline_mod.PipelineStepState:
    with db(True) as d:
        if not pipeline_mod.cancel_step(d, sid, step_key):
            raise HTTPException(409, "Étape absente ou déjà terminée")
        states = {s.key: s for s in pipeline_mod.pipeline_status(d, sid)}
        return states[step_key]


@router.post(
    "/sessions/{sid}/pipeline/{step_key}/retry",
    response_model=pipeline_mod.PipelineStepState,
)
def retry_pipeline_step(sid: int, step_key: str) -> pipeline_mod.PipelineStepState:
    with db(True) as d:
        if not pipeline_mod.retry_step(d, sid, step_key):
            raise HTTPException(409, "Étape absente ou encore active")
        states = {s.key: s for s in pipeline_mod.pipeline_status(d, sid)}
        return states[step_key]
