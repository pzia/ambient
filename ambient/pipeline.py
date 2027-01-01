"""#180 phase 1 : socle de file orchestrée pour la chaîne beta.

File persistante d'étapes avec **dépendances entre étapes**, états,
reprise après interruption, retry borné et idempotence. Réutilise les
tables `requests` (file d'exécution) et `documents` (résultats terminaux)
— **aucun changement de schéma**. La définition du pipeline (étapes +
dépendances) est snapshotée dans `runtime` au lancement, avec la revision
de la session : toute modification de la session rend les étapes non
terminées **obsolètes**.

États d'une étape :
- ``waiting``   : dépendances non satisfaites
- ``pending``   : éligible, en file (``requests``, tries=0)
- ``retry``     : en file avec backoff (``requests``, tries>0)
- ``completed`` : résultat stocké (``documents``, status=completed)
- ``failed``    : retries épuisés (``documents``, status=failed)
- ``cancelled`` : annulée par l'utilisateur (documents, status=cancelled)
- ``stale``     : session modifiée après le snapshot (status=stale)
- ``blocked``   : une dépendance a échoué/été annulée (status=blocked)

L'exécution effective des étapes (STT, LLM, export) est branchée par
``register_handler`` — phase 2. Les handlers sont injectables : aucun
réseau en CI.
"""

import json
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

PIPELINE_KIND = "pipeline"
MAX_TRIES = 3


class PipelineStep(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    kind: str = Field(min_length=1, max_length=50)  # stt | llm | export …
    depends_on: list[str] = []
    config: dict[str, Any] = {}


class PipelineDef(BaseModel):
    """Définition snapshot d'un pipeline pour une session."""

    sid: int
    rev: int  # revision de la session au lancement (snapshot d'entrée)
    steps: list[PipelineStep]
    created_at: float = Field(default_factory=time.time)


class PipelineStepState(BaseModel):
    key: str
    kind: str
    depends_on: list[str] = []
    state: str  # waiting | pending | retry | completed | failed | cancelled | stale | blocked
    tries: int = 0
    result: dict[str, Any] | None = None


class PipelineDefineRequest(BaseModel):
    steps: list[PipelineStep] = Field(min_length=1)


# kind d'étape -> handler d'exécution. Handler : (sid, step, config) ->
# résultat JSON-serializable, ou None en cas d'échec (retry borné).
StepHandler = Callable[[int, PipelineStep], Any]
HANDLERS: dict[str, StepHandler] = {}


def register_handler(kind: str, handler: StepHandler) -> None:
    HANDLERS[kind] = handler


def _def_key(sid: int) -> str:
    return f"pipeline:{sid}"


def _request_key(step_key: str) -> str:
    return step_key


def get_definition(d, sid: int) -> PipelineDef | None:
    row = d.execute(
        "select value from runtime where key=?", (_def_key(sid),)
    ).fetchone()
    return PipelineDef.model_validate_json(row[0]) if row else None


def define_pipeline(d, sid: int, steps: list[PipelineStep]) -> PipelineDef:
    """#180 : snapshotte la définition du pipeline pour une session.

    Refuse de remplacer un pipeline actif (étapes non terminales) : il
    faut d'abord annuler ou attendre la fin pour éviter les doubles files.
    """
    from . import core

    session = core.session(d, sid)  # KeyError si absent
    keys = [s.key for s in steps]
    if len(keys) != len(set(keys)):
        raise ValueError("Clés d'étapes dupliquées")
    known = set(keys)
    for s in steps:
        unknown = set(s.depends_on) - known
        if unknown:
            raise ValueError(f"Dépendances inconnues : {sorted(unknown)}")
    existing = get_definition(d, sid)
    if existing is not None:
        states = pipeline_status(d, sid)
        if any(s.state in ("pending", "retry", "waiting") for s in states):
            raise ValueError("Un pipeline actif existe déjà pour cette session")
    definition = PipelineDef(sid=sid, rev=session["rev"], steps=steps)
    d.execute(
        "insert or replace into runtime values(?,?)",
        (_def_key(sid), definition.model_dump_json()),
    )
    return definition


def _terminal_documents(d, sid: int) -> dict[str, dict]:
    """Documents terminaux indexés par clé d'étape."""
    out = {}
    for row in d.execute(
        "select source,value from documents where sid=? and kind=?", (sid, PIPELINE_KIND)
    ):
        out[row["source"]] = json.loads(row["value"])
    return out


def _pending_requests(d, sid: int) -> dict[str, Any]:
    out = {}
    for row in d.execute(
        "select source,tries,due from requests where sid=? and kind=?",
        (sid, PIPELINE_KIND),
    ):
        out[row["source"]] = row
    return out


def pipeline_status(d, sid: int) -> list[PipelineStepState]:
    """État déduit de chaque étape du pipeline d'une session."""
    definition = get_definition(d, sid)
    if definition is None:
        return []
    docs = _terminal_documents(d, sid)
    reqs = _pending_requests(d, sid)
    by_key = {s.key: s for s in definition.steps}
    states: dict[str, str] = {}
    for key, doc in docs.items():
        states[key] = doc.get("status", "completed")
    result: list[PipelineStepState] = []
    for step in definition.steps:
        if step.key in states:
            state = states[step.key]
            result.append(
                PipelineStepState(
                    key=step.key,
                    kind=step.kind,
                    depends_on=step.depends_on,
                    state=state,
                    tries=(
                        reqs[step.key]["tries"]
                        if step.key in reqs
                        else docs[step.key].get("tries", 0)
                    ),
                    result=docs[step.key],
                )
            )
            continue
        if step.key in reqs:
            row = reqs[step.key]
            result.append(
                PipelineStepState(
                    key=step.key,
                    kind=step.kind,
                    depends_on=step.depends_on,
                    state="pending" if row["tries"] == 0 else "retry",
                    tries=row["tries"],
                )
            )
            continue
        # Pas de document terminal ni de file : en attente de dépendances
        deps_done = all(
            states.get(dep) == "completed" for dep in step.depends_on if dep in by_key
        )
        blocked = any(
            states.get(dep) in ("failed", "cancelled", "stale", "blocked")
            for dep in step.depends_on
        )
        state = "blocked" if blocked else ("waiting" if not deps_done else "pending")
        result.append(
            PipelineStepState(
                key=step.key, kind=step.kind, depends_on=step.depends_on, state=state
            )
        )
    return result


def _store_terminal(d, sid: int, step_key: str, status: str, **extra: Any) -> None:
    payload = {"status": status, "step": step_key, "at": time.time(), **extra}
    d.execute(
        "insert or replace into documents(sid,rev,kind,source,value) values(?,?,?,?,?)",
        (sid, 0, PIPELINE_KIND, step_key, json.dumps(payload, ensure_ascii=False)),
    )
    d.execute(
        "delete from requests where sid=? and kind=? and source=?",
        (sid, PIPELINE_KIND, step_key),
    )


def enqueue_ready(d, sid: int) -> None:
    """Enfile les étapes éligibles (dépendances terminées) non encore en
    file. Idempotent : ``insert or ignore`` sur la clé primaire."""
    definition = get_definition(d, sid)
    if definition is None:
        return
    states = {s.key: s.state for s in pipeline_status(d, sid)}
    reqs = _pending_requests(d, sid)
    docs = _terminal_documents(d, sid)
    for step in definition.steps:
        if step.key in reqs or step.key in docs:
            continue
        if all(states.get(dep) == "completed" for dep in step.depends_on):
            d.execute(
                "insert or ignore into requests(sid,rev,kind,source,tries,due)"
                " values(?,?,?,?,0,?)",
                (sid, definition.rev, PIPELINE_KIND, step.key, 0),
            )


def cancel_step(d, sid: int, step_key: str) -> bool:
    """Annule une étape en file ou en attente. Retourne False si absente
    ou déjà terminée."""
    states = {s.key: s for s in pipeline_status(d, sid)}
    step = states.get(step_key)
    if step is None or step.state in ("completed", "failed", "cancelled", "stale"):
        return False
    _store_terminal(d, sid, step_key, "cancelled")
    # Les étapes dépendantes déduiront « blocked » à la lecture
    return True


def retry_step(d, sid: int, step_key: str) -> bool:
    """Relance une étape échouée, annulée ou bloquée. Retourne False si
    absente ou encore active."""
    states = {s.key: s for s in pipeline_status(d, sid)}
    step = states.get(step_key)
    if step is None or step.state not in ("failed", "cancelled", "blocked"):
        return False
    d.execute(
        "delete from documents where sid=? and kind=? and source=?",
        (sid, PIPELINE_KIND, step_key),
    )
    enqueue_ready(d, sid)
    return True


def step(now: float, limit: int = 4) -> int:
    """#180 phase 1 : une passe du worker de pipeline.

    - Rejette les étapes obsolètes (session modifiée après le snapshot).
    - Enfile les étapes éligibles.
    - Exécute au plus ``limit`` étapes dues via leurs handlers injectables,
      avec retry borné (MAX_TRIES) et backoff. L'appel au handler est HORS
      transaction ; le résultat est stocké dans une nouvelle transaction.
    Retourne le nombre d'étapes exécutées.
    """
    from .store import db

    executed = 0
    with db(True) as d:
        # Rejet des résultats obsolètes : rev de session != snapshot
        rows = d.execute(
            "select key,value from runtime where key like 'pipeline:%'"
        ).fetchall()
        for row in rows:
            definition = PipelineDef.model_validate_json(row["value"])
            current = d.execute(
                "select rev from sessions where id=?", (definition.sid,)
            ).fetchone()
            if current and current[0] != definition.rev:
                for s in pipeline_status(d, definition.sid):
                    if s.state in ("pending", "retry", "waiting"):
                        _store_terminal(d, definition.sid, s.key, "stale")
        # Enfile les étapes éligibles de chaque pipeline
        for row in rows:
            definition = PipelineDef.model_validate_json(row["value"])
            enqueue_ready(d, definition.sid)
        due = d.execute(
            "select * from requests where kind=? and tries<? and due<=? limit ?",
            (PIPELINE_KIND, MAX_TRIES, now, limit),
        ).fetchall()
        jobs = []
        for r in due:
            req_def = get_definition(d, r["sid"])
            if req_def is None:
                d.execute(
                    "delete from requests where sid=? and kind=? and source=?",
                    (r["sid"], PIPELINE_KIND, r["source"]),
                )
                continue
            step_def = next(
                (s for s in req_def.steps if s.key == r["source"]), None
            )
            if step_def is None:
                d.execute(
                    "delete from requests where sid=? and kind=? and source=?",
                    (r["sid"], PIPELINE_KIND, r["source"]),
                )
                continue
            # Backoff borné
            d.execute(
                "update requests set tries=tries+1,due=? where sid=? and kind=? and source=?",
                (now + 60 * (r["tries"] + 1), r["sid"], PIPELINE_KIND, r["source"]),
            )
            jobs.append((req_def, step_def, r))
    for definition, step_def, r in jobs:
        handler = HANDLERS.get(step_def.kind)
        value = None
        if handler is not None:
            try:
                value = handler(definition.sid, step_def)
            except Exception:
                value = None
        with db(True) as d2:
            # Fraîcheur revérifiée avant stockage
            current = d2.execute(
                "select rev from sessions where id=?", (definition.sid,)
            ).fetchone()
            if not current or current[0] != definition.rev:
                _store_terminal(d2, definition.sid, step_def.key, "stale")
            elif value is None and r["tries"] + 1 >= MAX_TRIES:
                _store_terminal(
                    d2, definition.sid, step_def.key, "failed", tries=r["tries"] + 1
                )
            elif value is None:
                pass  # reste en file avec backoff pour le prochain retry
            else:
                _store_terminal(
                    d2, definition.sid, step_def.key, "completed", result=value
                )
                executed += 1
    return executed


# Enregistrement des handlers d'étapes par défaut (#180 phase 2 : export,
# llm, stt). Import en bas de module pour éviter l'import circulaire :
# pipeline_steps importe pipeline pour register_handler.
from . import pipeline_steps as _pipeline_steps  # noqa: E402,F401
