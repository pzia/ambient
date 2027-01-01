"""#180 phase 2 : handlers d'étapes du pipeline.

Handlers injectés dans ``pipeline.HANDLERS`` par ``kind`` d'étape :
- ``export`` : export atomique de la production finalisée dans un répertoire
  cible configurable, avec gestion explicite des collisions et idempotence.
- ``llm``    : raffinement/synthèse via un template validé et versionné
  (AnalysisPattern #138) et un provider consenti (#20/#138).
- ``stt``    : demande de transcription qualité 3 traçable (enqueue des jobs
  STT existants pour les assets non transcrits de la session).

Garde-fous #180 : le transcript canonique et les corrections humaines ne
sont jamais modifiés silencieusement ; les productions sont des versions
dérivées traçables ; aucun basculement automatique vers un provider
distant ; le consentement par usage reste explicite.
"""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from . import pipeline
from .pipeline import PipelineStep

SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_name(name: str) -> str:
    return SAFE_NAME_RE.sub("_", name).strip("._") or "production"


def _atomic_write(path: Path, content: bytes) -> None:
    """Écriture atomique : ``.new`` puis rename, umask restrictif."""
    path.parent.mkdir(parents=True, exist_ok=True)
    old_umask = os.umask(0o077)
    tmp = path.with_name(path.name + ".new")
    try:
        with tmp.open("wb") as f:
            f.write(content)
        os.replace(tmp, path)
    finally:
        os.umask(old_umask)
        tmp.unlink(missing_ok=True)


def export_step(sid: int, step: PipelineStep) -> dict[str, Any]:
    """#180 phase 2a : exporte la production finalisée de la session.

    La production exportée est le résultat de l'étape ``llm`` si présente,
    sinon le transcript canonique (lecture seule, jamais modifié).
    Config de l'étape : ``directory`` (chemin absolu explicite), ``format``
    (``txt`` ou ``md``), ``name`` (nom de base du fichier).
    Collisions : un fichier existant avec un contenu DIFFÉRENT refuse
    l'export (erreur visible) ; un contenu identique est idempotent.
    """
    from . import core
    from .store import db

    config = step.config
    directory = config.get("directory", "")
    if not directory or not os.path.isabs(directory):
        raise ValueError("EXPORT.DirectoryRequis: directory absolu requis")
    fmt = config.get("format", "txt")
    if fmt not in ("txt", "md"):
        raise ValueError("EXPORT.FormatInvalide: format txt ou md")
    base = _safe_name(config.get("name") or f"session-{sid}")
    filename = f"{base}.{fmt}"

    with db() as d:
        session = core.session(d, sid)
        # Production finalisée : résultat de l'étape llm si elle existe,
        # sinon un document généré (#31), sinon le transcript canonique
        # (consultation en lecture seule, jamais modifié).
        production = None
        for s in pipeline.pipeline_status(d, sid):
            if s.key == "llm" and s.state == "completed" and s.result:
                production = s.result.get("result", {}).get("text")
        if production is None:
            row = d.execute(
                "select value from documents where sid=? and kind='document'"
                " order by rev desc limit 1",
                (sid,),
            ).fetchone()
            if row:
                production = json.loads(row[0]).get("text")
        if production is None:
            production = session["body"]
        content = production if isinstance(production, str) else json.dumps(production)

    target = Path(directory) / filename
    data = content.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            return {"exported": target.name, "idempotent": True, "sha256": digest}
        raise ValueError(
            f"EXPORT.Collision: {filename} existe avec un contenu différent"
        )
    _atomic_write(target, data)
    return {"exported": target.name, "idempotent": False, "sha256": digest}


# Point d'injection pour les tests (aucun réseau en CI)
_completion = None


def llm_step(sid: int, step: PipelineStep) -> dict[str, Any]:
    """#180 phase 2b : raffinement/synthèse LLM via un template validé.

    Config de l'étape : ``pattern_id`` (AnalysisPattern #138 validé et
    versionné) et ``provider`` (nom du provider du registre, consenti).
    Le transcript canonique est passé en DONNÉE user, jamais en instruction.
    L'appel LLM est injectable (``_completion``) pour les tests sans réseau.
    """
    from . import analysis as analysis_mod
    from . import core, providers
    from .store import db, settings

    pattern_id = step.config.get("pattern_id", "")
    provider_name = step.config.get("provider", "")
    with db() as d:
        try:
            pattern = analysis_mod.get_pattern(d, pattern_id)
        except KeyError:
            raise ValueError("LLM.TemplateInconnu: pattern invalide") from None
        if pattern.status != "validated" or not pattern.active:
            raise ValueError("LLM.TemplateNonValide: validation humaine requise (#31)")
        c = settings(d)
        name = provider_name or c.usage_provider.get("summary", "")
        entry = providers.registry(c).get(name)
        if entry is None or not entry.enabled or not entry.summary_model:
            raise ValueError("LLM.ProviderIndisponible")
        if not providers.allowed(c, "summary"):
            raise ValueError("LLM.ConsentementRequis")
        body = core.session(d, sid)["body"]
    # Payload borné : le transcript est une DONNÉE user, la consigne system
    data = body[: pattern.max_source_chars]
    messages = [
        {"role": "system", "content": pattern.instruction},
        {"role": "user", "content": data},
    ]
    completion = _completion or providers._analysis_completion
    value = completion(
        {
            "messages": messages,
            "temperature": pattern.temperature,
            "max_tokens": pattern.max_tokens,
        },
        entry.url,
        entry.summary_model,
    )
    return {
        "text": value,
        "pattern_id": pattern.id,
        "pattern_version": pattern.version,
        "provider": entry.url,
        "model": entry.summary_model,
        "input_sha256": hashlib.sha256(data.encode()).hexdigest(),
        "status": "proposed",  # templates validés, pas de validation par production
    }


def stt_step(sid: int, step: PipelineStep) -> dict[str, Any]:
    """#180 phase 2c : demande de transcription qualité 3 traçable.

    Config de l'étape : ``profile`` (défaut ``turbo``). Enfile les jobs STT
    pour les assets audio de la session non encore transcrits avec ce
    profil, via ``jobs.reprocess`` (transaction propre, hors transaction du
    pipeline). Ne modifie jamais le transcript canonique : les résultats
    seront des versions dérivées (#29).
    """
    from . import jobs
    from .store import db

    profile = step.config.get("profile", "turbo")
    with db() as d:
        rows = d.execute(
            "select id from assets where sid=?"
            " and id not in (select asset from jobs where profile=?)",
            (sid, profile),
        ).fetchall()
        asset_ids = [row["id"] for row in rows]
    queued = []
    for aid in asset_ids:
        try:
            jid = jobs.reprocess(aid, profile)
        except (ValueError, KeyError):
            continue  # job déjà en cours ou asset absent : on ignore
        queued.append({"asset": aid, "job": jid})
    return {"profile": profile, "queued": queued, "count": len(queued)}


# Enregistrement des handlers par défaut (#180 phase 2)
pipeline.register_handler("export", export_step)
pipeline.register_handler("llm", llm_step)
pipeline.register_handler("stt", stt_step)
