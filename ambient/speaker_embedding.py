"""Empreintes vocales locales optionnelles (#81).

Interface injectable : le backend réel (sherpa-onnx) se branche sur le poste
cible avec un modèle versionné ; les tests CI utilisent un **moteur simulé
étiqueté**, sans modèle ni donnée privée. Le stub sherpa-onnx retourne None
tant qu'aucun modèle n'est configuré (mode dégradé honnête).

Garde-fous (#81) :
- **Consentement explicite** requis avant tout calcul ou stockage d'embedding
  (état persisté dans ``runtime``).
- **Effacement** possible des embeddings (global ou par alias), tracée.
- **Seuil de similarité** configurable, présenté comme cible à calibrer sur le
  poste cible (#190), jamais comme une mesure acquise.
- **Gestion des inconnus** : sous le seuil, le locuteur reste « inconnu » —
  aucune attribution forcée.
- **Priorité des décisions humaines** : un embedding n'est calculé que lors
  d'une action manuelle explicite ; il ne remplace jamais une confirmation
  humaine et n'alimente pas de corpus sans consentement.
"""

import hashlib
import json
import math
import time

from . import observability

CONSENT_KEY = "speaker-embedding-consent"
THRESHOLD_KEY = "speaker-embedding-threshold"
DEFAULT_THRESHOLD = 0.75  # cible à calibrer sur le poste cible (#190)
SIMULATED_MODEL = "simulated-v1"
SHERPA_MODEL = "sherpa-onnx-speaker-embedding"
VECTOR_DIM = 16


def _read_runtime(d, key: str):
    row = d.execute("select value from runtime where key=?", (key,)).fetchone()
    return row[0] if row else None


def _write_runtime(d, key: str, value: str) -> None:
    d.execute("insert or replace into runtime values(?,?)", (key, value))


def consent_given(d) -> bool:
    """Consentement explicite persisté (#81)."""
    return _read_runtime(d, CONSENT_KEY) == "granted"


def set_consent(d, granted: bool) -> None:
    """Définit le consentement ; le retirer n'efface pas les embeddings (voir
    ``erase_embeddings`` pour un effacement explicite et tracée)."""
    _write_runtime(d, CONSENT_KEY, "granted" if granted else "revoked")
    observability.log_event(
        "SPEAKER.EMBEDDING_CONSENT",
        component="speakers",
        ids={"granted": granted},
    )


def threshold(d) -> float:
    """Seuil de similarité configurable (cible à calibrer, #190)."""
    raw = _read_runtime(d, THRESHOLD_KEY)
    if raw is None:
        return DEFAULT_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_THRESHOLD
    return min(1.0, max(0.0, value))


def set_threshold(d, value: float) -> float:
    value = min(1.0, max(0.0, float(value)))
    _write_runtime(d, THRESHOLD_KEY, str(value))
    return value


def _simulated_embedding(pcm: bytes) -> dict:
    """Moteur simulé étiqueté (#81, CI/tests) : vecteur déterministe dérivé
    des octets audio, normalisé. Aucune mesure réelle n'est prétendue."""
    digest = hashlib.sha256(pcm).digest()
    vector = [
        (digest[i % len(digest)] / 255.0) * 2.0 - 1.0 for i in range(VECTOR_DIM)
    ]
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    vector = [v / norm for v in vector]
    return {"vector": vector, "model": SIMULATED_MODEL, "version": "1"}


def _sherpa_embedding(pcm: bytes):
    """Backend sherpa-onnx : stub honnête tant qu'aucun modèle versionné
    n'est configuré sur le poste cible (#81 phase 1)."""
    return None


def compute_embedding(pcm: bytes, simulated: bool = False):
    """Calcule un embedding vocal local (#81).

    Retourne ``{"vector": [...], "model": ..., "version": ...}`` ou ``None``
    si le backend n'est pas disponible. ``simulated=True`` utilise le moteur
    simulé étiqueté (tests CI uniquement).
    """
    if not pcm:
        return None
    if simulated:
        return _simulated_embedding(pcm)
    return _sherpa_embedding(pcm)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Similarité cosinus entre deux embeddings (borne [-1, 1])."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def is_known(d, embedding_a: list[float], embedding_b: list[float]) -> bool:
    """#81 : un embedding est « connu » seulement au-dessus du seuil
    configuré ; sinon le locuteur reste inconnu (gestion des inconnus)."""
    return cosine_similarity(embedding_a, embedding_b) >= threshold(d)


def erase_embeddings(d, alias: str | None = None) -> int:
    """Efface les embeddings stockés (#81), globalement ou par alias.

    Tracé via observability ; les profils et assignations sont conservés.
    Retourne le nombre de profils modifiés.
    """
    if alias is None:
        rows = d.execute(
            "update speaker_profiles set embedding=null, embedding_model=null,"
            " updated=? where embedding is not null",
            (time.time(),),
        )
    else:
        alias_norm = alias.casefold().strip()
        rows = d.execute(
            "update speaker_profiles set embedding=null, embedding_model=null,"
            " updated=? where alias=? and embedding is not null",
            (time.time(), alias_norm),
        )
    observability.log_event(
        "SPEAKER.EMBEDDINGS_ERASED",
        component="speakers",
        ids={"alias": alias, "count": rows.rowcount},
    )
    return rows.rowcount


def load_embedding(d, alias: str):
    """Charge l'embedding d'un profil (vecteur décodé + modèle), ou None."""
    row = d.execute(
        "select embedding, embedding_model from speaker_profiles where alias=?",
        (alias.casefold().strip(),),
    ).fetchone()
    if not row or row["embedding"] is None:
        return None
    try:
        vector = json.loads(row["embedding"])
    except (TypeError, ValueError):
        return None
    return {"vector": vector, "model": row["embedding_model"]}


SIMULATED_KEY = "speaker-embedding-simulated"


def simulated_enabled(d) -> bool:
    """Active le moteur simulé étiqueté (#81) — réservés aux tests CI."""
    return _read_runtime(d, SIMULATED_KEY) == "1"


def set_simulated_enabled(d, enabled: bool) -> None:
    _write_runtime(d, SIMULATED_KEY, "1" if enabled else "0")


def load_asset_audio(asset: str) -> bytes | None:
    """Lit les octets audio d'un asset local (#81), ou None si absent.

    Les assets sont des fichiers WAV stockés sous ``root()/hot/``.
    """
    from .store import root

    path = root() / "hot" / asset
    if not path.is_file():
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None
