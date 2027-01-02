import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool

from . import analysis as analysis_mod
from . import (
    api_models,
    archive,
    audio,
    core,
    glossary,
    model_catalog,
    observability,
    providers,
    speaker_attribution,
    speaker_embedding,
)
from . import pipeline as pipeline_mod
from .access import authorize
from .config import Settings, STTProfile
from .diagnostics import doctor
from .reconciliation import ReconciliationState
from .reconciliation import get_state as get_reconciliation_state
from .store import db, rows, settings
from .version import VERSION

app = FastAPI(version=VERSION, title="Ambient")
P = "/api/v1"
URL = "http://127.0.0.1:8765"


class ApiRequestLog:
    """#265 : journal API structuré dans le store centralisé (métrologie).

    Middleware **ASGI pur** — il ne touche ni au canal `receive` ni au canal
    `send` (seule une enveloppe d'observation du statut) : les uploads
    chunked et le middleware `ImportLimit` (413 en cours de réception)
    conservent leur sémantique exacte. La route journalisée est le gabarit
    typé (``/api/v1/sessions/{sid}``), jamais le chemin brut ; aucun corps,
    en-tête ou paramètre n'est journalisé.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = time.monotonic()
        status = 500

        async def observe(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            return await send(message)

        try:
            await self.app(scope, receive, observe)
        finally:
            route = scope.get("route")
            template = getattr(route, "path", None) or scope.get("path", "")
            observability.log_event(
                "API.REQUEST",
                component="api",
                method=scope.get("method", ""),
                route=template,
                status_code=status,
                duration_ms=(time.monotonic() - started) * 1000,
            )

# #96 : schéma d'erreur REST uniforme et typé. Les codes sont stables.
ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    500: "INTERNAL",
}


class ErrorDetail(BaseModel):
    code: str
    message: str
    id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


# #96 : réponses typées des nouveaux endpoints de supervision.
class JobState(BaseModel):
    id: int
    asset: str
    sid: int | None = None
    profile: STTProfile
    state: api_models.JobStatus
    tries: int
    due: float


class JobListResponse(BaseModel):
    items: list[JobState]
    total: int
    offset: int
    limit: int


class WorkerState(BaseModel):
    worker: str
    state: str
    heartbeat: float | None = None
    retry_count: int = 0
    next_retry_at: float | None = None
    last_error_code: str | None = None


class WorkerListResponse(BaseModel):
    items: list[WorkerState]


def error_response(request: Request, status: int, message: str) -> JSONResponse:
    """Réponse d'erreur uniforme ; jamais de secret dans le message."""
    rid = getattr(request.state, "request_id", None)
    body = ErrorResponse(
        error=ErrorDetail(
            code=ERROR_CODES.get(status, "HTTP_ERROR"), message=message, id=rid
        )
    )
    return JSONResponse(body.model_dump(exclude_none=True), status)


class ImportLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].rstrip("/") != P + "/import":
            return await self.app(scope, receive, send)
        remaining = (
            audio.MAX_INPUT + 65536
        )  # multipart envelope, file checked separately

        async def bounded():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413)
            return message

        await self.app(scope, bounded, send)


app.add_middleware(ImportLimit)


@app.middleware("http")
async def guard(req: Request, next_call):
    rid = uuid.uuid4().hex
    req.state.request_id = rid
    if req.headers.get("host") != URL[7:] or req.headers.get("origin", URL) != URL:
        return error_response(req, 403, "Accès refusé")
    if req.url.path.startswith(P):
        code = authorize(
            req.method, req.url.path[len(P) :], req.headers.get("authorization", "")
        )
        if code != 200:
            return error_response(req, code, "Authentification refusée")
    try:
        r = await next_call(req)
    except Exception as exc:
        # Ne ni le query string (recherches privées) ni str(exc) (secrets).
        observability.log_event(
            "API.INTERNAL",
            level="error",
            component="api",
            error_code="API.INTERNAL",
            ids={"request": rid},
            kind=type(exc).__name__,
            method=req.method,
            route=req.url.path,
        )
        return error_response(req, 500, "Erreur interne")
    r.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "X-Request-ID": rid,
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src blob:; frame-ancestors 'none'",
        }
    )
    return r


# #265 : ajoutée en dernier → middleware utilisateur la plus externe ; ASGI
# pur, elle n'altère ni receive ni send (uploads chunked préservés).
app.add_middleware(ApiRequestLog)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else None
    response = error_response(request, exc.status_code, detail or "Erreur HTTP")
    response.headers.update(exc.headers or {})
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return error_response(request, 422, "Paramètres invalides")


@app.exception_handler(KeyError)
async def missing(request, exc):
    return error_response(request, 404, "Ressource introuvable")


@app.get(P + "/status")
def status() -> api_models.DoctorResponse:
    return doctor()


@app.get(P + "/settings")
def config() -> Settings:
    with db() as d:
        return settings(d)


@app.get(P + "/devices")
def devices() -> api_models.DeviceList:
    return api_models.DeviceList(
        sources=audio.sources(), volumes=list(archive.volumes())
    )


@app.put(P + "/settings")
def configure(c: Settings) -> Settings:
    with db(True) as d:
        d.execute("update config set value=?", (c.model_dump_json(),))
    return c


# #93 : catalogue des modèles STT, installation explicite et activation.
@app.get(P + "/models", response_model=list[model_catalog.ModelStatus])
def list_models() -> list[model_catalog.ModelStatus]:
    with db() as d:
        return model_catalog.list_models(d)


@app.post(
    P + "/models/{profile}/install",
    response_model=model_catalog.ModelInstallResponse,
)
def install_model(profile: str) -> model_catalog.ModelInstallResponse:
    """#93 : installation sur action explicite, checksum vérifié, atomique.

    Exécuté HORS transaction (téléchargement réseau + filesystem).
    """
    if profile not in model_catalog.CATALOG:
        raise HTTPException(404)
    if profile not in model_catalog.INSTALLABLE:
        raise HTTPException(409, "Installation par téléchargement non disponible")
    try:
        return model_catalog.install_model(profile)
    except model_catalog.ModelInstallError as exc:
        raise HTTPException(409, str(exc)) from None


@app.put(
    P + "/models/{profile}/active",
    response_model=model_catalog.ModelStatus,
)
def set_model_active(
    profile: str, req: model_catalog.ProfileActiveRequest
) -> model_catalog.ModelStatus:
    """#93 : active/désactive un profil dans Settings.profiles (aucune installation)."""
    if profile not in model_catalog.CATALOG:
        raise HTTPException(404)
    try:
        with db(True) as d:
            return model_catalog.set_profile_active(d, profile, req.active)
    except model_catalog.ModelInstallError as exc:
        raise HTTPException(409, str(exc)) from None


class CaptureToggle(BaseModel):
    enabled: StrictBool


@app.put(P + "/capture/record")
def set_record(t: CaptureToggle) -> bool:
    with db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.record',?) where id=1",
            (t.enabled,),
        )
    return t.enabled


@app.put(P + "/capture/live")
def set_live(t: CaptureToggle) -> bool:
    with db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.live',?) where id=1",
            (t.enabled,),
        )
    return t.enabled


@app.get(P + "/sessions")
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
        from .core import current_target

        target = current_target(d)
        open_sid = target["sid"] if target else None
        for item in items:
            item["is_open"] = item["id"] == open_sid
        return items


@app.post(P + "/sessions")
def new() -> int:
    with db(True) as d:
        return core.create(d)


class MergeRequest(BaseModel):
    source_sid: int


class SplitRequest(BaseModel):
    pos: int


@app.post(P + "/sessions/{sid}/merge")
def merge(sid: int, req: MergeRequest) -> int:
    with db(True) as d:
        try:
            return core.merge(d, sid, req.source_sid)
        except core.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError:
            raise HTTPException(404) from None


@app.post(P + "/sessions/{sid}/split")
def split(sid: int, req: SplitRequest) -> int:
    with db(True) as d:
        try:
            return core.split(d, sid, req.pos)
        except core.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError:
            raise HTTPException(404) from None


@app.post(P + "/sessions/{sid}/continue")
def continue_session(sid: int) -> int:
    with db(True) as d:
        try:
            return core.continue_session(d, sid)
        except core.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError:
            raise HTTPException(404) from None


@app.post(P + "/import")
def ingest(file: UploadFile) -> int:
    if not (file.content_type or "").startswith("audio/"):
        raise HTTPException(415)
    try:
        return audio.decode(file.file)
    except audio.Oversized:
        raise HTTPException(413) from None
    except (ValueError, subprocess.SubprocessError):
        raise HTTPException(422) from None


@app.get(P + "/sessions/{sid}")
def get(sid: int) -> api_models.Transcript:
    with db() as d:
        return core.transcript(d, sid)


# #198 : decorations légères pour le rafraîchissement dynamique de la
# coloration syntaxique sans recharger tout le transcript.
@app.get(
    P + "/sessions/{sid}/decorations",
    response_model=list[api_models.Decoration],
)
def get_decorations(sid: int) -> list[api_models.Decoration]:
    with db() as d:
        core.session(d, sid)  # KeyError → 404 via handler
        return [
            api_models.Decoration(**dec) for dec in core.decorations(d, sid)
        ]


@app.get(P + "/sessions/{sid}/reconciliation", response_model=ReconciliationState)
def reconciliation_state(sid: int) -> ReconciliationState:
    with db() as d:
        if not d.execute("select 1 from sessions where id=?", (sid,)).fetchone():
            raise KeyError(sid)
        return get_reconciliation_state(d, sid)


# --- Pièces jointes ---

ATTACHMENTS_KEY = "attachments"


def _load_attachments() -> list[dict]:
    with db() as d:
        row = d.execute(
            "select value from runtime where key=?", (ATTACHMENTS_KEY,)
        ).fetchone()
        return json.loads(row[0]) if row else []


def _update_attachments(mutator):
    """#152 : applique ``mutator(items) -> items`` dans UNE transaction
    ``begin immediate``. La lecture et l'écriture sont sérialisées entre
    writers concurrentes : aucune modification confirmée n'est perdue."""
    with db(True) as d:
        row = d.execute(
            "select value from runtime where key=?", (ATTACHMENTS_KEY,)
        ).fetchone()
        items = json.loads(row[0]) if row else []
        items = mutator(items)
        d.execute(
            "insert or replace into runtime values(?,?)",
            (ATTACHMENTS_KEY, json.dumps(items)),
        )
        return items


@app.post(P + "/attachments")
async def upload_attachment(file: UploadFile) -> api_models.AttachmentSummary:
    from . import attachments as att

    content = await file.read()
    try:
        result = att.extract_attachment(file.filename or "attachment", content)
    except att.TooLarge:
        raise HTTPException(413, "Fichier trop volumineux") from None
    except att.UnsupportedFormat:
        raise HTTPException(415, "Format non supporté") from None
    except att.Malformed:
        raise HTTPException(422, "Fichier malformé") from None
    except att.ExtractionError:
        raise HTTPException(422, "Extraction impossible") from None
    item = {
        "id": result["sha256"][:16],
        "filename": result["filename"],
        "format": result["format"],
        "sha256": result["sha256"],
        "size": result["size"],
        "text": result["text"],
        "created_at": __import__("time").time(),
    }
    _update_attachments(lambda items: items + [item])
    # Ne pas retourner le texte complet dans la réponse de liste
    return api_models.AttachmentSummary(
        **{k: v for k, v in item.items() if k != "text"}
    )


@app.get(P + "/attachments")
def list_attachments() -> list[api_models.AttachmentSummary]:
    items = _load_attachments()
    return [
        api_models.AttachmentSummary(
            **{k: v for k, v in item.items() if k != "text"}
        )
        for item in items
    ]


@app.get(P + "/attachments/{aid}")
def get_attachment(aid: str) -> api_models.AttachmentDetail:
    for item in _load_attachments():
        if item["id"] == aid:
            return api_models.AttachmentDetail(**item)
    raise KeyError


@app.delete(P + "/attachments/{aid}")
def delete_attachment(aid: str) -> bool:
    def mutator(items: list[dict]) -> list[dict]:
        new_items = [item for item in items if item["id"] != aid]
        if len(new_items) == len(items):
            raise KeyError(aid)
        return new_items

    _update_attachments(mutator)
    return True


@app.post(P + "/sessions/{sid}/speakers")
def speaker(sid: int, alias: str) -> int:
    with db(True) as d:
        return core.confirm(d, sid, alias)


class ConfirmSpeakerRequest(BaseModel):
    alias: str
    name: str | None = None
    asset: str | None = None


@app.post(P + "/sessions/{sid}/speakers/confirm")
def confirm_speaker(sid: int, req: ConfirmSpeakerRequest) -> int:
    with db(True) as d:
        try:
            return core.confirm_speaker(d, sid, req.alias, req.name, req.asset, origin="manual")
        except KeyError as e:
            raise HTTPException(400, str(e)) from None


@app.get(P + "/sessions/{sid}/speakers/conflicts")
def speaker_conflicts(sid: int) -> list[api_models.SpeakerConflict]:
    with db() as d:
        core.session(d, sid)  # vérifie que la session existe
        return core.detect_speaker_conflicts(d, sid)


class ReassignSpeakerRequest(BaseModel):
    asset: str
    new_alias: str


@app.post(P + "/sessions/{sid}/speakers/reassign")
def reassign_speaker(sid: int, req: ReassignSpeakerRequest) -> int:
    with db(True) as d:
        try:
            return core.reassign_speaker(d, sid, req.asset, req.new_alias)
        except KeyError as e:
            raise HTTPException(404, str(e)) from None


@app.get(P + "/sessions/{sid}/speakers/assignments")
def speaker_assignments(sid: int) -> list[api_models.SpeakerAssignment]:
    with db() as d:
        core.session(d, sid)
        return core.speaker_assignments(d, sid)


# --- #235 : attribution des locuteurs au niveau du passage de texte ---
@app.get(P + "/sessions/{sid}/speakers/next-alias")
def next_speaker_alias(sid: int) -> api_models.SpeakerAliasResponse:
    """#235 : prochain alias générique « speakerN » pour l'attribution au passage."""
    with db() as d:
        return api_models.SpeakerAliasResponse(alias=core.next_speaker_alias(d, sid))


@app.delete(P + "/sessions/{sid}/speakers/{alias}")
def detach_speaker(sid: int, alias: str, line: int | None = None) -> api_models.SpeakerDetachResponse:
    """#235 : retire le label `@alias:` du texte (désolidarisation).

    ``line`` (1-indexé, optionnel) limite le retrait à une occurrence.
    """
    with db(True) as d:
        try:
            removed = core.detach_speaker(d, sid, alias, line)
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        return api_models.SpeakerDetachResponse(removed=removed)


# --- #81 : empreintes vocales locales optionnelles ---
class EmbeddingConsentRequest(BaseModel):
    granted: bool


@app.get(P + "/speakers/embedding/consent")
def embedding_consent_get() -> api_models.EmbeddingConsentResponse:
    """#81 : consentement actuel aux empreintes vocales locales."""
    with db() as d:
        return api_models.EmbeddingConsentResponse(
            granted=speaker_embedding.consent_given(d)
        )


@app.put(P + "/speakers/embedding/consent")
def embedding_consent_put(
    req: EmbeddingConsentRequest,
) -> api_models.EmbeddingConsentResponse:
    """#81 : définit le consentement (retrait ≠ effacement des embeddings)."""
    with db(True) as d:
        speaker_embedding.set_consent(d, req.granted)
        return api_models.EmbeddingConsentResponse(granted=req.granted)


@app.delete(P + "/speakers/embeddings")
def embeddings_erase(
    alias: str | None = None,
) -> api_models.EmbeddingsEraseResponse:
    """#81 : efface les embeddings (tous, ou un alias avec ``?alias=``)."""
    with db(True) as d:
        erased = speaker_embedding.erase_embeddings(d, alias)
        return api_models.EmbeddingsEraseResponse(erased=erased)


# --- #235 phase 2 : attribution automatique au passage (validation humaine) ---
class AttributionAcceptRequest(BaseModel):
    alias: str


@app.get(P + "/sessions/{sid}/speakers/attributions")
def speaker_attributions(sid: int) -> api_models.AttributionsResponse:
    """#235 phase 2 : propositions d'attribution automatique au passage.

    Calcul pur : aucune modification du texte. Soumises à validation humaine.
    """
    with db() as d:
        core.session(d, sid)
        return api_models.AttributionsResponse(
            suggestions=[
                api_models.AttributionSuggestionResponse(**s)
                for s in speaker_attribution.suggest_attributions(d, sid)
            ]
        )


@app.post(P + "/sessions/{sid}/speakers/attributions/{key}/accept")
def accept_attribution(
    sid: int, key: str, req: AttributionAcceptRequest
) -> api_models.AttributionAcceptResponse:
    """#235 phase 2 : accepte une proposition (insertion tracée de l'alias)."""
    with db(True) as d:
        try:
            rev = speaker_attribution.accept_attribution(d, sid, key, req.alias)
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        return api_models.AttributionAcceptResponse(rev=rev)


@app.post(P + "/sessions/{sid}/speakers/attributions/{key}/reject")
def reject_attribution(sid: int, key: str) -> bool:
    """#235 phase 2 : rejette une proposition (ne sera plus proposée)."""
    with db(True) as d:
        try:
            speaker_attribution.reject_attribution(d, sid, key)
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        return True


@app.get(P + "/sessions/{sid}/raw")
def raw(sid: int) -> list[api_models.RawJob]:
    with db() as d:
        return rows(
            d,
            "select jobs.id,asset,profile,state,tries,due,result,events from jobs join assets on assets.id=asset"
            " where sid=? and assets.id not like 'tech-%' order by jobs.id",  # #102 : pas les assets techniques
            sid,
        )


@app.get(P + "/jobs")
def list_jobs(
    state: str = "", profile: str = "", offset: int = 0, limit: int = 100
) -> JobListResponse:
    """#96 : liste paginée et typée des jobs (filtres state/profile)."""
    where, params = ["1=1"], []
    if state:
        where.append("jobs.state=?")
        params.append(state)
    if profile:
        where.append("jobs.profile=?")
        params.append(profile)
    clause = " and ".join(where)
    with db() as d:
        total = d.execute(
            f"select count(*) from jobs where {clause}", params
        ).fetchone()[0]
        items = rows(
            d,
            f"select jobs.id,asset,profile,state,tries,due,assets.sid from jobs"
            f" left join assets on assets.id=asset where {clause}"
            " order by jobs.id desc limit ? offset ?",
            *params,
            max(1, min(limit, 200)),
            max(offset, 0),
        )
    return JobListResponse(
        items=[JobState(**i) for i in items], total=total, offset=offset, limit=limit
    )


@app.get(P + "/jobs/{jid}")
def get_job(jid: int) -> JobState:
    """#96 : état typé d'un job."""
    with db() as d:
        row = d.execute(
            "select jobs.id,asset,profile,state,tries,due,assets.sid from jobs"
            " left join assets on assets.id=asset where jobs.id=?", (jid,)
        ).fetchone()
    if not row:
        raise KeyError
    return JobState(**dict(row))


@app.get(P + "/workers")
def list_workers() -> WorkerListResponse:
    """#96 : état observable (heartbeat/retry) des workers."""
    from . import workers

    return WorkerListResponse(
        items=[WorkerState(**w) for w in workers.list_workers()]
    )


@app.post(P + "/jobs/{jid}/{action}")
def control_job(jid: int, action: Literal["cancel", "retry"]) -> str:
    with db(True) as d:
        try:
            return core.control_job(d, jid, action)
        except core.Conflict:
            raise HTTPException(409, "État incompatible") from None


class ReprocessRequest(BaseModel):
    profile: STTProfile


@app.post(P + "/assets/{aid}/reprocess")
def reprocess(aid: str, req: ReprocessRequest) -> int:
    from . import jobs
    try:
        return jobs.reprocess(aid, req.profile)
    except KeyError:
        raise HTTPException(404, "Asset introuvable") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@app.get(P + "/assets/{aid}/versions")
def versions(aid: str, profile: str = "tiny") -> list[api_models.JobVersion]:
    from . import jobs
    return [
        api_models.JobVersion(**row) for row in jobs.job_versions(aid, profile)
    ]


@app.get(P + "/assets/{aid}/compare")
def compare(aid: str) -> api_models.EngineComparison:
    from . import jobs
    return api_models.EngineComparison(**jobs.compare_engines(aid))


class SelectVersionRequest(BaseModel):
    profile: str
    text: str | None = None
    force: bool = False


@app.post(P + "/sessions/{sid}/assets/{aid}/select-version")
def select_version(
    sid: int, aid: str, req: SelectVersionRequest
) -> api_models.SelectVersionResponse:
    """#80 : choisit explicitement une version STT de manière réversible."""
    with db(True) as d:
        try:
            return api_models.SelectVersionResponse(
                **core.select_asset_version(d, sid, aid, req.profile, req.text, req.force)
            )
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None


class RenameRequest(BaseModel):
    title: str


@app.put(P + "/sessions/{sid}/title")
def rename_session(sid: int, req: RenameRequest) -> api_models.SessionTitleResponse:
    """#115 : renommage manuel (titre seul, body/rev intacts)."""
    with db(True) as d:
        try:
            title = core.rename(d, sid, req.title)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return api_models.SessionTitleResponse(id=sid, title=title)


@app.get(P + "/sessions/{sid}/title/suggest")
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


# --- #94 phase 1 : glossaire local (table runtime, aucun changement de schéma) ---
class GlossaryEntryRequest(BaseModel):
    term: str
    replacement: str = ""


@app.get(P + "/glossary")
def glossary_list() -> api_models.GlossaryListResponse:
    """#94 : liste locale des entrées du glossaire."""
    with db() as d:
        return api_models.GlossaryListResponse(
            entries=[api_models.GlossaryEntryResponse(**e) for e in glossary.list_entries(d)]
        )


@app.post(P + "/glossary")
def glossary_add(req: GlossaryEntryRequest) -> api_models.GlossaryEntryResponse:
    """#94 : ajoute une entrée validée (terme + correction optionnelle)."""
    with db(True) as d:
        try:
            entry = glossary.add_entry(d, req.term, req.replacement)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return api_models.GlossaryEntryResponse(**entry)


@app.put(P + "/glossary/{entry_id}")
def glossary_update(
    entry_id: int, req: GlossaryEntryRequest
) -> api_models.GlossaryEntryResponse:
    """#94 : modifie une entrée existante."""
    with db(True) as d:
        try:
            entry = glossary.update_entry(d, entry_id, req.term, req.replacement)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        except KeyError:
            raise HTTPException(404, "Entrée introuvable") from None
        return api_models.GlossaryEntryResponse(**entry)


@app.delete(P + "/glossary/{entry_id}")
def glossary_delete(entry_id: int) -> bool:
    """#94 : supprime une entrée existante."""
    with db(True) as d:
        try:
            glossary.delete_entry(d, entry_id)
        except KeyError:
            raise HTTPException(404, "Entrée introuvable") from None
        return True


# --- #94 phase 2 : suggestions de corrections, validation humaine explicite ---
@app.get(P + "/glossary/suggestions")
def glossary_suggestions() -> api_models.GlossarySuggestionsResponse:
    """#94 phase 2 : suggestions issues des corrections humaines."""
    with db() as d:
        return api_models.GlossarySuggestionsResponse(
            suggestions=[
                api_models.GlossarySuggestionResponse(**s)
                for s in glossary.correction_suggestions(d)
            ]
        )


@app.post(P + "/glossary/suggestions/{seq}/accept")
def glossary_accept_suggestion(seq: int) -> api_models.GlossaryEntryResponse:
    """#94 phase 2 : accepte une suggestion (ajout au glossaire)."""
    with db(True) as d:
        try:
            entry = glossary.accept_suggestion(d, seq)
        except KeyError:
            raise HTTPException(404, "Suggestion introuvable ou traitée") from None
        return api_models.GlossaryEntryResponse(**entry)


@app.post(P + "/glossary/suggestions/{seq}/reject")
def glossary_reject_suggestion(seq: int) -> bool:
    """#94 phase 2 : rejette une suggestion (ne sera plus proposée)."""
    with db(True) as d:
        try:
            glossary.reject_suggestion(d, seq)
        except KeyError:
            raise HTTPException(404, "Suggestion introuvable ou traitée") from None
        return True


# --- #115 phase 1 : état ouvert/fermé de la cible d'acquisition ---
@app.post(P + "/sessions/{sid}/open", response_model=api_models.SessionTargetResponse)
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


@app.post(P + "/sessions/{sid}/close", response_model=api_models.SessionTargetResponse)
def close_session_target(sid: int) -> api_models.SessionTargetResponse:
    """Ferme ``sid`` si c'est la cible d'acquisition ouverte."""
    with db(True) as d:
        core.session(d, sid)  # KeyError → 404 via handler
        core.close_target(d, sid)
        return api_models.SessionTargetResponse(sid=sid, is_open=False)


@app.get(P + "/target", response_model=api_models.SessionTargetResponse)
def current_session_target() -> api_models.SessionTargetResponse:
    """#115 : la cible d'acquisition actuellement ouverte (sid=null si aucune)."""
    with db() as d:
        target = core.current_target(d)
        if target is None:
            return api_models.SessionTargetResponse(sid=None, is_open=False)
        return api_models.SessionTargetResponse(
            sid=target["sid"], is_open=True, rev=target["rev"], since=target["since"]
        )


@app.put(P + "/sessions/{sid}/pin")
def pin(sid: int, value: bool) -> bool:
    with db(True) as d:
        core.session(d, sid)
        d.execute("update sessions set pin=? where id=?", (value, sid))
    return value


@app.get(
    P + "/audio/{aid}",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "audio/wav": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
def preview(aid: str) -> FileResponse:
    with db() as d:
        if settings(d).record:
            raise HTTPException(409, "Suspendre la capture pour écouter")
        a = d.execute("select * from assets where id=?", (aid,)).fetchone()
        if not a:
            raise KeyError
    path = archive.location(a)
    if not path.is_file() or path.is_symlink():
        raise KeyError
    return FileResponse(path, media_type="audio/wav")


@app.post(P + "/sessions/{sid}/operations")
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


@app.get(
    P + "/sessions/{sid}/events",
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


@app.post(P + "/provider-key")
async def key(request: Request) -> bool:
    data = await request.body()
    if len(data) > 4096 or not data.isascii() or b"\n" in data:
        raise HTTPException(422)
    with db() as d:
        c = settings(d)
    if not c.provider:
        raise HTTPException(409)
    archive.publish(providers.credentials(c.provider), data)
    return True


@app.get(P + "/sessions/{sid}/documents")
def documents(sid: int) -> list[api_models.DocumentVersion]:
    with db() as d:
        return rows(
            d, "select * from documents where sid=? order by rev desc limit 50", sid
        )


# --- #31 : génération d'un document depuis un template validé ---
@app.post(
    P + "/sessions/{sid}/documents/generate",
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


@app.post(P + "/sessions/{sid}/stt/{aid}")
def external(sid: int, aid: str) -> bool:
    with db(True) as d:
        if not settings(d).allow_stt:
            raise HTTPException(403)
        if not d.execute(
            "select 1 from assets where sid=? and id=?", (sid, aid)
        ).fetchone():
            raise KeyError
        providers.enqueue(d, sid, aid)
    return True


# --- #138 : socle d'analyse à la demande par LLM (patterns versionnés) ---


@app.get(P + "/analysis/patterns", response_model=list[analysis_mod.AnalysisPattern])
def list_analysis_patterns() -> list[analysis_mod.AnalysisPattern]:
    with db() as d:
        return analysis_mod.list_patterns(d)


@app.post(
    P + "/analysis/patterns",
    response_model=analysis_mod.AnalysisPattern,
)
def create_analysis_pattern(pattern: analysis_mod.AnalysisPattern) -> analysis_mod.AnalysisPattern:
    with db(True) as d:
        return analysis_mod.create_pattern(d, pattern)


@app.get(
    P + "/analysis/patterns/{pattern_id}",
    response_model=analysis_mod.AnalysisPattern,
)
def get_analysis_pattern(pattern_id: str) -> analysis_mod.AnalysisPattern:
    with db() as d:
        try:
            return analysis_mod.get_pattern(d, pattern_id)
        except KeyError:
            raise HTTPException(404) from None


class AnalysisActiveRequest(BaseModel):
    active: StrictBool


@app.put(
    P + "/analysis/patterns/{pattern_id}/active",
    response_model=analysis_mod.AnalysisPattern,
)
def set_analysis_pattern_active(
    pattern_id: str, req: AnalysisActiveRequest
) -> analysis_mod.AnalysisPattern:
    with db(True) as d:
        try:
            return analysis_mod.set_pattern_active(d, pattern_id, req.active)
        except KeyError:
            raise HTTPException(404) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None


# --- #31 : validation humaine des templates avant activation ---
@app.post(
    P + "/analysis/patterns/{pattern_id}/validate",
    response_model=analysis_mod.AnalysisPattern,
)
def validate_analysis_pattern(pattern_id: str) -> analysis_mod.AnalysisPattern:
    """Validation humaine explicite : proposed → validated (actif)."""
    with db(True) as d:
        try:
            return analysis_mod.validate_pattern(d, pattern_id)
        except KeyError:
            raise HTTPException(404) from None


@app.post(
    P + "/analysis/patterns/{pattern_id}/reject",
    response_model=analysis_mod.AnalysisPattern,
)
def reject_analysis_pattern(pattern_id: str) -> analysis_mod.AnalysisPattern:
    """Rejet d'un template : → rejected (inactif)."""
    with db(True) as d:
        try:
            return analysis_mod.reject_pattern(d, pattern_id)
        except KeyError:
            raise HTTPException(404) from None


class AnalysisPreviewRequest(BaseModel):
    sid: int
    selection: list[int] = []


class AnalysisPreviewMessage(BaseModel):
    role: str
    content: str


class AnalysisPreviewResponse(BaseModel):
    pattern_id: str
    pattern_version: int
    sid: int
    truncated: bool
    source_chars: int
    messages: list[AnalysisPreviewMessage]
    temperature: float
    max_tokens: int
    output_structure: str


@app.post(
    P + "/analysis/patterns/{pattern_id}/preview",
    response_model=AnalysisPreviewResponse,
)
def preview_analysis_pattern(
    pattern_id: str, req: AnalysisPreviewRequest
) -> AnalysisPreviewResponse:
    """#138 : aperçu exact des données qui seront transmises, borné et
    sans appel distant. Le consentement explicite précède tout appel."""
    with db() as d:
        try:
            pattern = analysis_mod.get_pattern(d, pattern_id)
        except KeyError:
            raise HTTPException(404) from None
        if not d.execute("select 1 from sessions where id=?", (req.sid,)).fetchone():
            raise HTTPException(404)
        return AnalysisPreviewResponse(
            **analysis_mod.preview_payload(d, pattern, req.sid, req.selection or None)
        )


@app.post(
    P + "/analysis/patterns/{pattern_id}/run",
    response_model=analysis_mod.AnalysisEnqueuedResponse,
)
def run_analysis_pattern(
    pattern_id: str, req: analysis_mod.AnalysisRunRequest
) -> analysis_mod.AnalysisEnqueuedResponse:
    """#138 phase 2 : enfile un job d'analyse asynchrone. Le consentement
    par usage et la résolution du provider sont vérifiés AVANT l'enqueue."""
    with db(True) as d:
        c = settings(d)
        try:
            pattern = analysis_mod.get_pattern(d, pattern_id)
        except KeyError:
            raise HTTPException(404) from None
        if pattern.status != "validated" or not pattern.active:
            # #31 : seule une validation humaine active un template
            raise HTTPException(409, "Template non validé (validation humaine requise)")
        if not d.execute("select 1 from sessions where id=?", (req.sid,)).fetchone():
            raise HTTPException(404)
        # Résout le provider : celui demandé par nom dans le registre, ou
        # l'affectation de l'usage summary par défaut.
        name = req.provider or c.usage_provider.get("summary", "")
        entry = providers.registry(c).get(name)
        if entry is None or not entry.enabled or not entry.summary_model:
            raise HTTPException(409, "Provider indisponible pour l'analyse")
        # #138 : le consentement explicite par usage précède TOUT appel,
        # même pour un provider marqué « de confiance ».
        if not providers.allowed(c, "summary"):
            raise HTTPException(403, "Consentement distant requis")
        analysis_mod.enqueue_analysis(d, pattern, req, entry.url, entry.summary_model)
        return analysis_mod.AnalysisEnqueuedResponse(sid=req.sid, pattern_id=pattern_id)


@app.get(
    P + "/analysis/patterns/{pattern_id}/runs/{sid}",
    response_model=analysis_mod.AnalysisRunStatusResponse,
)
def analysis_run_status(
    pattern_id: str, sid: int
) -> analysis_mod.AnalysisRunStatusResponse:
    with db() as d:
        return analysis_mod.get_analysis_status(d, pattern_id, sid)


@app.post(
    P + "/analysis/patterns/{pattern_id}/runs/{sid}/cancel",
    response_model=bool,
)
def cancel_analysis_run(pattern_id: str, sid: int) -> bool:
    with db(True) as d:
        return analysis_mod.cancel_analysis(d, pattern_id, sid)


# --- #180 phase 1 : file orchestrée de pipeline (socle) ---
@app.post(
    P + "/sessions/{sid}/pipeline",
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


@app.get(
    P + "/sessions/{sid}/pipeline",
    response_model=list[pipeline_mod.PipelineStepState],
)
def get_session_pipeline(sid: int) -> list[pipeline_mod.PipelineStepState]:
    with db() as d:
        if not d.execute("select 1 from sessions where id=?", (sid,)).fetchone():
            raise HTTPException(404)
        return pipeline_mod.pipeline_status(d, sid)


@app.post(
    P + "/sessions/{sid}/pipeline/{step_key}/cancel",
    response_model=pipeline_mod.PipelineStepState,
)
def cancel_pipeline_step(sid: int, step_key: str) -> pipeline_mod.PipelineStepState:
    with db(True) as d:
        if not pipeline_mod.cancel_step(d, sid, step_key):
            raise HTTPException(409, "Étape absente ou déjà terminée")
        states = {s.key: s for s in pipeline_mod.pipeline_status(d, sid)}
        return states[step_key]


@app.post(
    P + "/sessions/{sid}/pipeline/{step_key}/retry",
    response_model=pipeline_mod.PipelineStepState,
)
def retry_pipeline_step(sid: int, step_key: str) -> pipeline_mod.PipelineStepState:
    with db(True) as d:
        if not pipeline_mod.retry_step(d, sid, step_key):
            raise HTTPException(409, "Étape absente ou encore active")
        states = {s.key: s for s in pipeline_mod.pipeline_status(d, sid)}
        return states[step_key]


# #96 : documente les réponses d'erreur typées dans le contrat OpenAPI.
# Aligne le contrat sur le runtime (handlers ci-dessus) ; les ajouts de codes
# sont additifs et passent deploy/compare_contract.py.
def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    raw = ErrorResponse.model_json_schema(ref_template="#/components/schemas/{model}")
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    for name, sub in raw.pop("$defs", {}).items():
        components[name] = sub
    components["ErrorResponse"] = raw
    content = {
        "application/json": {
            "schema": {"$ref": "#/components/schemas/ErrorResponse"}
        }
    }
    labels = {
        "401": "Non authentifié",
        "403": "Accès refusé",
        "404": "Ressource introuvable",
        "409": "Conflit",
        "422": "Paramètres invalides",
        "500": "Erreur interne",
    }
    for path_item in schema["paths"].values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            responses = operation.setdefault("responses", {})
            for code, label in labels.items():
                responses[code] = {"description": label, "content": content}
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi  # type: ignore[method-assign]

dist = Path(__file__).resolve().parents[1] / "frontend/dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True))
