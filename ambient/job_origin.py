"""#206 phase 2 : origine des jobs STT (live / retraitement).

Stockage additif dans la table ``runtime`` existante (clé ``job-origin``,
JSON ``{"asset:profile": origin}``) : AUCUN changement de schéma. La clé est
le couple unique ``(asset, profile)`` de la table ``jobs`` — stable même si
un job est recréé (contrairement au rowid, réutilisable par SQLite).

Un job sans marqueur a une origine indeterminée : les diagnostics la
signalent honnêtement au lieu d'inventer une ventilation live/retraitement.
"""

import json

from . import observability

ORIGIN_KEY = "job-origin"
LIVE = "live"
REPROCESS = "reprocess"
UNKNOWN = "unknown"


def _key(asset: str, profile: str) -> str:
    return f"{asset}:{profile}"


def _load(d) -> dict:
    row = d.execute(
        "select value from runtime where key=?", (ORIGIN_KEY,)
    ).fetchone()
    if not row:
        return {}
    try:
        origins = json.loads(row[0])
    except ValueError:
        return {}
    return origins if isinstance(origins, dict) else {}


def origins_map(d) -> dict:
    """Retourne ``{"asset:profile": origin}`` pour la ventilation diagnostics."""
    return _load(d)


def mark_origin(
    d, asset: str, profile: str, origin: str, overwrite: bool = False
) -> None:
    """Marque l'origine d'un couple (asset, profile).

    Par défaut n'écrase pas une origine déjà connue (la capture ne doit pas
    re-marquer un job retraité). ``overwrite=True`` est réservé à
    ``reprocess()`` : une action explicite de retraitement redéfinit
    l'origine du job courant.
    """
    if origin not in (LIVE, REPROCESS):
        raise ValueError(f"Origine inconnue : {origin}")
    origins = _load(d)
    key = _key(asset, profile)
    if not overwrite and key in origins:
        return
    origins[key] = origin
    d.execute(
        "insert or replace into runtime values(?,?)",
        (ORIGIN_KEY, json.dumps(origins)),
    )
    observability.log_event(
        "JOB.ORIGIN_MARKED",
        component="jobs",
        ids={"asset": asset, "profile": profile, "origin": origin},
    )
