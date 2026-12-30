from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

WORD_RE = re.compile(r"[\wÀ-ÖØ-öø-ÿ'-]+", re.UNICODE)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'")
    words = WORD_RE.findall(text)
    return " ".join(words)


def text_key(text: str) -> str:
    return normalize_text(text)


def disagreement(a: str, b: str) -> float:
    """WER symétrisé et borné, sans dépendance externe."""
    aw, bw = normalize_text(a).split(), normalize_text(b).split()
    if not aw and not bw:
        return 0.0
    if not aw or not bw:
        return 1.0
    prev = list(range(len(bw) + 1))
    for i, x in enumerate(aw, 1):
        cur = [i]
        for j, y in enumerate(bw, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j-1] + (x != y)))
        prev = cur
    dist = prev[-1]
    return float(min(1.5, dist / max(1, max(len(aw), len(bw)))))


def local_interest(avg_logprob: float | None, no_speech: float | None, duration: float, text: str) -> float:
    # 0..1 : favorise parole plausible mais pas triviale, et pénalise hallucinations/silence.
    lp = -1.0 if avg_logprob is None else avg_logprob
    ns = 0.5 if no_speech is None else no_speech
    conf = 1.0 / (1.0 + math.exp(-3.0 * (lp + 0.75)))
    uncertainty = 1.0 - conf
    speech = 1.0 - min(1.0, max(0.0, ns))
    words = len(normalize_text(text).split())
    density = min(1.0, words / max(1.0, duration * 1.4))
    length_fit = max(0.0, 1.0 - abs(duration - 9.0) / 12.0)
    return max(0.0, min(1.0, 0.35 * speech + 0.25 * density + 0.20 * length_fit + 0.20 * uncertainty))


def lexical_novelty(text: str, corpus_counts: Counter[str]) -> float:
    words = set(normalize_text(text).split())
    if not words:
        return 0.0
    rare = sum(1.0 / math.sqrt(1 + corpus_counts[w]) for w in words)
    return min(1.0, rare / max(1.0, len(words) * 0.65))
