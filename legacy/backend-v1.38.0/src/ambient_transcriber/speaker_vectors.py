from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Iterable

PORTABLE_MODEL = "portable-spectral-pitch-v1"


@dataclass(slots=True)
class Voiceprint:
    vector: list[float]
    quality: float
    duration_seconds: float
    model: str = PORTABLE_MODEL


def normalize_vector(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm <= 1e-12:
        return [0.0 for _ in vector]
    return [x / norm for x in vector]


def cosine_similarity(a: Iterable[float], b: Iterable[float]) -> float:
    aa, bb = list(a), list(b)
    if len(aa) != len(bb) or not aa:
        return -1.0
    an = math.sqrt(sum(x * x for x in aa))
    bn = math.sqrt(sum(x * x for x in bb))
    if an <= 1e-12 or bn <= 1e-12:
        return -1.0
    return sum(x * y for x, y in zip(aa, bb)) / (an * bn)


def encode_vector(vector: list[float]) -> bytes:
    return json.dumps(vector, separators=(",", ":")).encode("utf-8")


def decode_vector(blob: bytes) -> list[float]:
    data = json.loads(bytes(blob).decode("utf-8"))
    return [float(x) for x in data]
