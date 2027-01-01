"""#94 phase 1 : glossaire local de terminologie et de corrections.

Stockage dans la table ``runtime`` existante (clé ``glossary``, JSON) :
AUCUN changement de schéma. Le glossaire reste local, réversible et soumis
à validation humaine : il ne modifie jamais le document canonique et n'envoie
rien à distance. Les suggestions issues des observations de correction sont
traitées dans une phase ultérieure (#94 phase 2).
"""

import json
import time

from . import observability

GLOSSARY_KEY = "glossary"
MAX_TERM_CHARS = 200
MAX_REPLACEMENT_CHARS = 500


def _load(d) -> list[dict]:
    row = d.execute(
        "select value from runtime where key=?", (GLOSSARY_KEY,)
    ).fetchone()
    if not row:
        return []
    try:
        entries = json.loads(row[0])
    except ValueError:
        return []
    return entries if isinstance(entries, list) else []


def _save(d, entries: list[dict]) -> None:
    d.execute(
        "insert or replace into runtime values(?,?)",
        (GLOSSARY_KEY, json.dumps(entries, ensure_ascii=False)),
    )


def list_entries(d) -> list[dict]:
    """Entrées du glossaire, dans l'ordre d'ajout."""
    return _load(d)


def _validate(term: str, replacement: str) -> tuple[str, str]:
    term = term.strip()
    replacement = replacement.strip()
    if not term:
        raise ValueError("Terme vide")
    if len(term) > MAX_TERM_CHARS:
        raise ValueError(f"Terme trop long (>{MAX_TERM_CHARS} caractères)")
    if len(replacement) > MAX_REPLACEMENT_CHARS:
        raise ValueError(
            f"Correction trop longue (>{MAX_REPLACEMENT_CHARS} caractères)"
        )
    return term, replacement


def add_entry(d, term: str, replacement: str = "") -> dict:
    """Ajoute une entrée validated (terme + correction optionnelle)."""
    term, replacement = _validate(term, replacement)
    entries = _load(d)
    entry = {
        "id": max((e["id"] for e in entries), default=0) + 1,
        "term": term,
        "replacement": replacement,
        "provenance": "human",
        "created": time.time(),
    }
    entries.append(entry)
    _save(d, entries)
    observability.log_event(
        "GLOSSARY.ADDED", component="glossary", ids={"entry": entry["id"]}
    )
    return entry


def update_entry(d, entry_id: int, term: str, replacement: str) -> dict:
    """Modifie une entrée existante. KeyError si l'entrée n'existe pas."""
    term, replacement = _validate(term, replacement)
    entries = _load(d)
    for entry in entries:
        if entry["id"] == entry_id:
            entry["term"] = term
            entry["replacement"] = replacement
            _save(d, entries)
            observability.log_event(
                "GLOSSARY.UPDATED", component="glossary", ids={"entry": entry_id}
            )
            return entry
    raise KeyError(entry_id)


def delete_entry(d, entry_id: int) -> None:
    """Supprime une entrée. KeyError si l'entrée n'existe pas."""
    entries = _load(d)
    remaining = [e for e in entries if e["id"] != entry_id]
    if len(remaining) == len(entries):
        raise KeyError(entry_id)
    _save(d, remaining)
    observability.log_event(
        "GLOSSARY.DELETED", component="glossary", ids={"entry": entry_id}
    )
