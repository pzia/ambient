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

import time
import uuid
from typing import Any

from pydantic import BaseModel, Field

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
    """Crée un pattern ; si l'id existe déjà, incrémente la version."""
    existing = d.execute(
        "select value from runtime where key like ? order by key desc limit 1",
        (f"{PATTERN_PREFIX}{pattern.id}:v%",),
    ).fetchone()
    if existing:
        previous = AnalysisPattern.model_validate_json(existing[0])
        pattern.version = previous.version + 1
    save_pattern(d, pattern)
    return pattern


def set_pattern_active(d, pattern_id: str, active: bool) -> AnalysisPattern:
    pattern = get_pattern(d, pattern_id)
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
