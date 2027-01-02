import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool

from . import analysis as analysis_mod
from . import (
    api_models,
    audio,
    core,
    glossary,
    observability,
    providers,
    speaker_attribution,
    speaker_embedding,
)
from .access import authorize
from .routes import admin, attachments, sessions, transcription
from .store import db, settings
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

# #254 : les routes sont réparties par domaine dans ambient/routes/ ; les
# routeurs sont montés sur l'application unique ci-dessous.
app.include_router(admin.router)
app.include_router(attachments.router)
app.include_router(sessions.router)
app.include_router(transcription.router)

# Ré-exports de compatibilité : certains tests et outils appellent ces
# fonctions directement (api.configure, api.config, api.changes, api.split).
from .routes.admin import config, configure  # noqa: E402,F401
from .routes.sessions import SplitRequest, changes, events, split  # noqa: E402,F401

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


# --- Locuteurs (#115, #235, #81) ---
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
