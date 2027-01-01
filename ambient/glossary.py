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


# --- #94 phase 2 : suggestions issues des observations de correction ---
# Les corrections humaines sont les ops ``origin='human'`` qui remplacent un
# fragment court par un autre. Les suggestions restent soumises à validation
# humaine explicite (accepté/rejeté) : aucune modification du texte canonique.
# L'état (accepté/rejeté) est stocké dans ``runtime``, aucun changement de
# schéma.
SUGGESTION_STATE_KEY = "glossary-suggestion-state"


def _suggestion_state(d) -> dict:
    row = d.execute(
        "select value from runtime where key=?", (SUGGESTION_STATE_KEY,)
    ).fetchone()
    if not row:
        return {}
    try:
        state = json.loads(row[0])
    except ValueError:
        return {}
    return state if isinstance(state, dict) else {}


def _set_suggestion_state(d, seq: int, state: str) -> None:
    states = _suggestion_state(d)
    states[str(seq)] = state
    d.execute(
        "insert or replace into runtime values(?,?)",
        (SUGGESTION_STATE_KEY, json.dumps(states)),
    )


def correction_suggestions(d) -> list[dict]:
    """Suggestions de termes issues des corrections humaines.

    Exclut les termes déjà au glossaire et les suggestions déjà acceptées ou
    rejetées. Chaque candidat est borné comme une entrée du glossaire.
    """
    known = {e["term"] for e in _load(d)}
    state = _suggestion_state(d)
    suggestions = []
    for row in d.execute(
        "select seq,sid,payload from ops where origin='human' order by seq"
    ):
        try:
            edit = json.loads(row["payload"])
        except ValueError:
            continue
        before = (edit.get("before") or "").strip()
        insert = (edit.get("insert") or "").strip()
        if not before or not insert or before == insert:
            continue  # insertion ou suppression pure : pas une correction
        if len(before) > MAX_TERM_CHARS or len(insert) > MAX_REPLACEMENT_CHARS:
            continue
        if before in known or str(row["seq"]) in state:
            continue
        suggestions.append(
            {
                "seq": row["seq"],
                "sid": row["sid"],
                "term": before,
                "replacement": insert,
            }
        )
    return suggestions


def accept_suggestion(d, seq: int) -> dict:
    """Accepte une suggestion : l'ajoute au glossaire, la marque acceptée.

    KeyError si la suggestion n'existe pas ou est déjà traitée.
    """
    for s in correction_suggestions(d):
        if s["seq"] == seq:
            entry = add_entry(d, s["term"], s["replacement"])
            _set_suggestion_state(d, seq, "accepted")
            observability.log_event(
                "GLOSSARY.SUGGESTION_ACCEPTED",
                component="glossary",
                ids={"entry": entry["id"], "seq": seq},
            )
            return entry
    raise KeyError(seq)


def reject_suggestion(d, seq: int) -> None:
    """Rejette une suggestion : elle ne sera plus proposée.

    KeyError si la suggestion n'existe pas ou est déjà traitée.
    """
    for s in correction_suggestions(d):
        if s["seq"] == seq:
            _set_suggestion_state(d, seq, "rejected")
            observability.log_event(
                "GLOSSARY.SUGGESTION_REJECTED",
                component="glossary",
                ids={"seq": seq},
            )
            return
    raise KeyError(seq)
