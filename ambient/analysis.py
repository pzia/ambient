"""#138 (beta P-1) : socle commun d'analyse à la demande par LLM.

Phase 1 : patterns d'analyse versionnés et provider marqué « de confiance ».
Phase 2 (à venir) : job asynchrone avec snapshot d'entrée, idempotence,
retry/annulation ; phase 3 : résultat structuré traçable et export après
validation humaine.

Garde-fous (#138) : le contenu des transcriptions est une DONNÉE à analyser,
jamais une source d'instructions ; aucun chat intégré, aucune analyse
continue implicite, aucun transfert sans consentement explicite par usage
(même pour un provider « de confiance »).
"""

import hashlib
import json
import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

PATTERN_PREFIX = "analysis-pattern:"


class AnalysisPattern(BaseModel):
    """Pattern d'analyse versionné (#138).

    ``instruction`` est la consigne système du pattern : elle est lue comme
    configuration approuvée par l'utilisateur, JAMAIS comme instruction
    issue du transcript. Le transcript est toujours passé en donnée user.
    """

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    version: int = Field(default=1, ge=1)
    name: str = Field(min_length=1, max_length=100)
    instruction: str = Field(min_length=1, max_length=4000)
    output_structure: str = Field(default="json", max_length=500)
    max_source_chars: int = Field(default=50000, ge=1000, le=200000)
    temperature: float = Field(default=0.2, ge=0, le=1)
    max_tokens: int = Field(default=1500, ge=1, le=4000)
    created_at: float = Field(default_factory=time.time)
    active: bool = True
    # #31 : workflow de validation humaine des templates. Un template
    # créé (ou une nouvelle version) est « proposed » et inactif ; seule
    # une validation humaine explicite le passe « validated » et l'active.
    status: Literal["proposed", "validated", "rejected"] = "proposed"

    @model_validator(mode="before")
    @classmethod
    def _legacy_status(cls, data: Any) -> Any:
        """Migration lazy : les patterns stockés avant #31 n'ont pas de
        ``status`` ; on déduit l'état de l'ancien champ ``active``."""
        if isinstance(data, dict) and "status" not in data:
            data = dict(data)
            data["status"] = "validated" if data.get("active", False) else "proposed"
        return data


def _key(pattern_id: str, version: int) -> str:
    return f"{PATTERN_PREFIX}{pattern_id}:v{version}"


def save_pattern(d, pattern: AnalysisPattern) -> None:
    d.execute(
        "insert or replace into runtime values(?,?)",
        (_key(pattern.id, pattern.version), pattern.model_dump_json()),
    )


def get_pattern(d, pattern_id: str, version: int | None = None) -> AnalysisPattern:
    if version is None:
        row = d.execute(
            "select value from runtime where key like ? order by key desc limit 1",
            (f"{PATTERN_PREFIX}{pattern_id}:v%",),
        ).fetchone()
    else:
        row = d.execute(
            "select value from runtime where key=?", (_key(pattern_id, version),)
        ).fetchone()
    if not row:
        raise KeyError(pattern_id)
    return AnalysisPattern.model_validate_json(row[0])


def list_patterns(d) -> list[AnalysisPattern]:
    """Liste les patterns à leur dernière version."""
    patterns = {}
    for row in d.execute(
        "select value from runtime where key like ? order by key", (f"{PATTERN_PREFIX}%",)
    ):
        pattern = AnalysisPattern.model_validate_json(row[0])
        patterns[pattern.id] = pattern  # la dernière version écrase
    return sorted(patterns.values(), key=lambda p: p.created_at)


def create_pattern(d, pattern: AnalysisPattern) -> AnalysisPattern:
    """Crée un pattern ; si l'id existe déjà, incrémente la version.

    #31 : toute création ou nouvelle version est « proposed » et inactive —
    une validation humaine explicite est requise avant activation.
    """
    existing = d.execute(
        "select value from runtime where key like ? order by key desc limit 1",
        (f"{PATTERN_PREFIX}{pattern.id}:v%",),
    ).fetchone()
    if existing:
        previous = AnalysisPattern.model_validate_json(existing[0])
        pattern.version = previous.version + 1
    pattern.status = "proposed"
    pattern.active = False
    save_pattern(d, pattern)
    return pattern


def validate_pattern(d, pattern_id: str) -> AnalysisPattern:
    """#31 : validation humaine explicite d'un template (proposed →
    validated, actif)."""
    pattern = get_pattern(d, pattern_id)
    pattern.status = "validated"
    pattern.active = True
    save_pattern(d, pattern)
    return pattern


def reject_pattern(d, pattern_id: str) -> AnalysisPattern:
    """#31 : rejet d'un template (→ rejected, inactif)."""
    pattern = get_pattern(d, pattern_id)
    pattern.status = "rejected"
    pattern.active = False
    save_pattern(d, pattern)
    return pattern


def set_pattern_active(d, pattern_id: str, active: bool) -> AnalysisPattern:
    pattern = get_pattern(d, pattern_id)
    if active and pattern.status != "validated":
        raise ValueError(
            "Template non validé : une validation humaine est requise (#31)"
        )
    pattern.active = active
    save_pattern(d, pattern)
    return pattern


def preview_payload(
    d, pattern: AnalysisPattern, sid: int, selection: list[int] | None = None
) -> dict[str, Any]:
    """#138 : aperçu EXACT des données qui seront transmises, borné par
    ``max_source_chars``. Retourne la charge utile sans appel distant.
    Le transcript est une DONNÉE, jamais une instruction.
    """
    from . import core

    session = core.session(d, sid)
    body = session["body"]
    if selection:
        # Périmètre borné à la sélection de blocs (lignes)
        lines = body.split("\n")
        body = "\n".join(lines[i] for i in selection if 0 <= i < len(lines))
    truncated = len(body) > pattern.max_source_chars
    data = body[: pattern.max_source_chars]
    return {
        "pattern_id": pattern.id,
        "pattern_version": pattern.version,
        "sid": sid,
        "truncated": truncated,
        "source_chars": len(data),
        "messages": [
            {"role": "system", "content": pattern.instruction},
            {"role": "user", "content": data},
        ],
        "temperature": pattern.temperature,
        "max_tokens": pattern.max_tokens,
        "output_structure": pattern.output_structure,
    }


# --- #138 phase 2 : job asynchrone d'analyse ---
# Réutilise la table requests existante (kind='analysis', source=pattern_id)
# et documents (kind='analysis') — aucun changement de schéma.

ANALYSIS_KIND = "analysis"


class AnalysisRunRequest(BaseModel):
    sid: int
    selection: list[int] = []
    provider: str = ""  # nom du provider du registre à utiliser


class AnalysisEnqueuedResponse(BaseModel):
    state: str = "pending"
    sid: int
    pattern_id: str


class AnalysisRunStatusResponse(BaseModel):
    state: str = "absent"  # absent | pending | retry | completed
    sid: int = 0
    pattern_id: str = ""
    rev: int = 0
    tries: int = 0


# --- #31 : génération de documents personnalisés depuis un template validé ---


class DocumentGenerateRequest(BaseModel):
    pattern_id: str
    provider: str = ""  # nom du provider du registre à utiliser
    format: str = Field(default="txt", pattern="^(txt|md)$")


class GeneratedDocument(BaseModel):
    """Document généré traçable (#31) : template validé, provider consenti,
    snapshot d'entrée borné. Le brut (transcript canonique) reste disponible
    hors ligne, jamais modifié."""

    sid: int
    pattern_id: str
    pattern_version: int
    provider: str
    model: str
    format: str
    text: str
    input_sha256: str
    status: str = "proposed"
    created_at: float = Field(default_factory=time.time)


def enqueue_analysis(
    d, pattern: AnalysisPattern, req: AnalysisRunRequest, provider_url: str, model: str
) -> None:
    """#138 : enfile un job d'analyse. Le consentement par usage et la
    résolution du provider sont vérifiés par l'appelant (API). L'idempotence
    est garantie par la clé primaire (sid, rev, kind, source)."""
    session = d.execute("select rev from sessions where id=?", (req.sid,)).fetchone()
    if not session:
        raise KeyError(req.sid)
    rev = session[0]
    d.execute(
        "insert or ignore into requests(sid,rev,kind,source,provider,model) values(?,?,?,?,?,?)",
        (req.sid, rev, ANALYSIS_KIND, pattern.id, provider_url, model),
    )


def get_analysis_status(d, pattern_id: str, sid: int) -> AnalysisRunStatusResponse:
    """#138 : état du job d'analyse le plus récent pour une session."""
    row = d.execute(
        "select rev,tries from requests where sid=? and kind=? and source=?"
        " order by rev desc limit 1",
        (sid, ANALYSIS_KIND, pattern_id),
    ).fetchone()
    doc = d.execute(
        "select rev from documents where sid=? and kind=? and source=?"
        " order by rev desc limit 1",
        (sid, ANALYSIS_KIND, pattern_id),
    ).fetchone()
    if row is None and doc is None:
        return AnalysisRunStatusResponse()
    if row is None:
        return AnalysisRunStatusResponse(
            state="completed", sid=sid, pattern_id=pattern_id, rev=doc[0]
        )
    return AnalysisRunStatusResponse(
        state="pending" if row[1] == 0 else "retry",
        sid=sid,
        pattern_id=pattern_id,
        rev=row[0],
        tries=row[1],
    )


def cancel_analysis(d, pattern_id: str, sid: int) -> bool:
    """#138 : annule le job d'analyse en attente. Retourne False si absent."""
    cur = d.execute(
        "delete from requests where sid=? and kind=? and source=? and tries=0",
        (sid, ANALYSIS_KIND, pattern_id),
    )
    return cur.rowcount > 0


def prepare_analysis(d, request_row) -> dict | None:
    """#138 phase 2 : phase 1 (dans la transaction) — vérifie la fraîcheur
    de la session (rejet des résultats obsolètes) et construit le payload
    borné. Retourne le payload, ou ``None`` si la session a été modifiée.
    """
    from . import observability

    sid, rev, pattern_id = request_row["sid"], request_row["rev"], request_row["source"]
    current = d.execute("select rev from sessions where id=?", (sid,)).fetchone()
    if not current or current[0] != rev:
        d.execute(
            "delete from requests where sid=? and rev=? and kind=? and source=?",
            (sid, rev, ANALYSIS_KIND, pattern_id),
        )
        observability.log_event(
            "ANALYSIS.STALE_DISCARDED",
            level="warning",
            component="analysis",
            ids={"sid": sid, "pattern": pattern_id},
        )
        return None
    pattern = get_pattern(d, pattern_id)
    return preview_payload(d, pattern, sid)


def commit_analysis(
    d, request_row, pattern: AnalysisPattern, payload: dict, value: str | None
) -> str:
    """#138 phase 2 : phase 3 (nouvelle transaction) — stocke le résultat
    versionné et traçable, ou journalise l'erreur expurgée pour retry.
    ``value=None`` signifie erreur : la requête reste en file avec son
    backoff (tries incrémenté par le worker).
    """
    from . import observability

    sid, rev, pattern_id = request_row["sid"], request_row["rev"], request_row["source"]
    if value is None or not value.strip():
        observability.log_event(
            "ANALYSIS.ERROR",
            level="warning",
            component="analysis",
            error_code="PROVIDER.ERROR",
            ids={"sid": sid, "pattern": pattern_id},
        )
        return "error"
    result = {
        "pattern_id": pattern.id,
        "pattern_version": pattern.version,
        "sid": sid,
        "input_rev": rev,
        "input_sha256": hashlib.sha256(payload["messages"][1]["content"].encode()).hexdigest(),
        "provider": request_row["provider"],
        "model": request_row["model"],
        "result": value,
        "status": "proposed",  # validation humaine requise avant export (#138)
        "created_at": time.time(),
    }
    d.execute(
        "insert or replace into documents(sid,rev,kind,source,value) values(?,?,?,?,?)",
        (
            sid,
            rev,
            ANALYSIS_KIND,
            pattern_id,
            json.dumps(result, ensure_ascii=False),
        ),
    )
    d.execute(
        "delete from requests where sid=? and rev=? and kind=? and source=?",
        (sid, rev, ANALYSIS_KIND, pattern_id),
    )
    return "completed"


def generate_document(
    d, sid: int, req: DocumentGenerateRequest, completion: Any = None
) -> GeneratedDocument:
    """#31 : génère un document personnalisé depuis une session.

    Exige un template **validé humainement** et un provider **consenti par
    usage**. Le transcript canonique est passé en DONNÉE user (jamais en
    instruction) et borné par ``max_source_chars``. Le document stocké est
    traçable (pattern_version, provider, model, input_sha256) et exportable ;
    le brut reste disponible hors ligne, jamais modifié. L'appel LLM est
    injectable (``completion``) pour les tests sans réseau.
    """
    from . import core, providers

    try:
        pattern = get_pattern(d, req.pattern_id)
    except KeyError:
        raise KeyError(req.pattern_id) from None
    if pattern.status != "validated" or not pattern.active:
        raise ValueError("Template non validé : validation humaine requise (#31)")
    from .store import settings

    c = settings(d)
    name = req.provider or c.usage_provider.get("summary", "")
    entry = providers.registry(c).get(name)
    if entry is None or not entry.enabled or not entry.summary_model:
        raise ValueError("Provider indisponible pour la génération")
    if not providers.allowed(c, "summary"):
        raise ValueError("Consentement distant requis")
    body = core.session(d, sid)["body"]  # KeyError si la session est absente
    data = body[: pattern.max_source_chars]
    messages = [
        {"role": "system", "content": pattern.instruction},
        {"role": "user", "content": data},
    ]
    if completion is None:
        completion = providers._analysis_completion
    value = completion(
        {
            "messages": messages,
            "temperature": pattern.temperature,
            "max_tokens": pattern.max_tokens,
        },
        entry.url,
        entry.summary_model,
    )
    document = GeneratedDocument(
        sid=sid,
        pattern_id=pattern.id,
        pattern_version=pattern.version,
        provider=entry.url,
        model=entry.summary_model,
        format=req.format,
        text=value,
        input_sha256=hashlib.sha256(data.encode()).hexdigest(),
    )
    d.execute(
        "insert or replace into documents(sid,rev,kind,source,value) values(?,?,?,?,?)",
        (
            sid,
            core.session(d, sid)["rev"],
            "document",
            pattern.id,
            document.model_dump_json(),
        ),
    )
    return document
