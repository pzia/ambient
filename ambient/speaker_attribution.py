"""#235 phase 2 : attribution automatique de locuteurs au niveau du passage.

Pour chaque ligne de texte sans label `@` en début de ligne, identifie
l'asset audio source via la provenance, calcule son embedding (service #81,
avec consentement explicite) et propose :
- l'alias d'un profil existant si la similarité dépasse le seuil configuré
  (locuteur reconnu → `@John`) ;
- sinon un alias générique **`speakerN`** déterministe (repli honnête, jamais
  de nom inventé).

**Aucune modification du texte** par cette analyse : les propositions sont
soumises à **validation humaine explicite** (accepté → insertion tracée de
l'alias dans le texte via `change` origin='human' ; rejeté → plus jamais
proposé). L'état est persisté dans `runtime`.
"""

import hashlib
import json
import re
import uuid

from . import core, speaker_embedding

STATE_KEY = "speaker-attr-suggestion-state"


def _state(d, sid: int) -> dict:
    row = d.execute(
        "select value from runtime where key=?", (STATE_KEY,)
    ).fetchone()
    if not row:
        return {}
    try:
        state = json.loads(row[0])
    except ValueError:
        return {}
    if not isinstance(state, dict):
        return {}
    # État par session : les clés sont préfixées par le sid.
    return {
        k.split(":", 1)[1]: v
        for k, v in state.items()
        if k.startswith(f"{sid}:")
    }


def _set_state(d, sid: int, key: str, value: str) -> None:
    row = d.execute(
        "select value from runtime where key=?", (STATE_KEY,)
    ).fetchone()
    states = {}
    if row:
        try:
            states = json.loads(row[0])
        except ValueError:
            states = {}
    if not isinstance(states, dict):
        states = {}
    states[f"{sid}:{key}"] = value
    d.execute(
        "insert or replace into runtime values(?,?)",
        (STATE_KEY, json.dumps(states)),
    )


def _line_asset(d, sid: int, start: int, end: int) -> str | None:
    """Asset audio source d'une plage de texte via la provenance (#235)."""
    for span in core.provenance_spans(d, sid):
        if span["origin"] not in ("append", "upgrade", "chronological"):
            continue
        oid = span["oid"]
        if not oid.startswith("audio:"):
            continue
        if span["start"] <= start and end <= span["end"]:
            # oid : « audio:{asset} » ou « audio:{asset}:partial:… »
            return oid.split(":")[1]
    return None


def _candidate_lines(body: str) -> list[tuple[int, int, str]]:
    """Lignes candidates : non vides, sans label `@` en début (1-indexé)."""
    result = []
    acc = 0
    for idx, ln in enumerate(body.split("\n")):
        if ln.strip() and not re.match(r"^@[^:\n]+:", ln):
            result.append((idx + 1, acc, ln))
        acc += len(ln) + 1
    return result


def _line_key(line_no: int, text: str) -> str:
    return f"{line_no}:{hashlib.sha256(text.encode()).hexdigest()[:12]}"


def suggest_attributions(d, sid: int) -> list[dict]:
    """Calcule les propositions d'attribution automatique (#235 phase 2).

    Ne modifie rien. Les propositions déjà acceptées ou rejetées sont
    exclues (état persisté dans ``runtime``).
    """
    s = core.session(d, sid)
    body = s["body"]
    state = _state(d, sid)
    profiles = []
    for row in d.execute(
        "select id,alias,embedding from speaker_profiles where embedding is not null"
    ):
        try:
            profiles.append(
                {"id": row["id"], "alias": row["alias"], "vector": json.loads(row["embedding"])}
            )
        except (TypeError, ValueError):
            continue
    used_generic = {alias for _, _, alias in core.parse(body)["speakers"]}
    used_generic |= {r[0] for r in d.execute("select alias from speaker_profiles")}
    suggestions = []
    for line_no, start, text in _candidate_lines(body):
        key = _line_key(line_no, text)
        if key in state:
            continue
        end = start + len(text)
        asset = _line_asset(d, sid, start, end)
        suggested = None
        reason = "unrecognized"
        profile_id = None
        if asset and speaker_embedding.consent_given(d):
            pcm = speaker_embedding.load_asset_audio(asset)
            emb = (
                speaker_embedding.compute_embedding(
                    pcm, simulated=speaker_embedding.simulated_enabled(d)
                )
                if pcm
                else None
            )
            if emb is not None:
                best = None
                for p in profiles:
                    sim = speaker_embedding.cosine_similarity(
                        emb["vector"], p["vector"]
                    )
                    if best is None or sim > best[0]:
                        best = (sim, p)
                if best and best[0] >= speaker_embedding.threshold(d):
                    suggested = best[1]["alias"]
                    reason = "recognized"
                    profile_id = best[1]["id"]
        if suggested is None:
            # Repli honnête : alias générique déterministe non utilisé
            n = 1
            while f"speaker{n}" in used_generic:
                n += 1
            suggested = f"speaker{n}"
            used_generic.add(suggested)
        suggestions.append(
            {
                "key": key,
                "line": line_no,
                "text": text,
                "asset": asset,
                "suggested_alias": suggested,
                "reason": reason,
                "profile_id": profile_id,
            }
        )
    return suggestions


def accept_attribution(d, sid: int, key: str, alias: str) -> int:
    """Acccepte une proposition : insère `@alias: ` en début de ligne.

    L'insertion est une édition tracée dans ``ops`` (``origin='human'``),
    avec rebase/conflits gérés par ``change``. Retourne la nouvelle révision.
    KeyError si la proposition est introuvable ou rejetée.
    """
    alias_norm = alias.casefold().strip()
    if not alias_norm:
        raise KeyError("Alias vide")
    if _state(d, sid).get(key) == "rejected":
        raise KeyError("Proposition rejetée")
    s = core.session(d, sid)
    for line_no, start, text in _candidate_lines(s["body"]):
        if _line_key(line_no, text) != key:
            continue
        core.change(
            d,
            sid,
            core.Edit(
                oid=uuid.uuid4().hex,
                base=s["rev"],
                pos=start,
                before="",
                insert=f"@{alias_norm}: ",
            ),
            origin="human",
        )
        _set_state(d, sid, key, "accepted")
        return s["rev"] + 1
    raise KeyError("Proposition introuvable")


def reject_attribution(d, sid: int, key: str) -> None:
    """Rejette une proposition : elle ne sera plus proposée (#235)."""
    known = {sug["key"] for sug in suggest_attributions(d, sid)}
    if key not in known and key not in _state(d, sid):
        raise KeyError("Proposition introuvable")
    _set_state(d, sid, key, "rejected")
