"""Scoring WER/CER partagé (#200).

Extraite de ``tests/smoke.py`` pour être réutilisée par ``ambient bench``
et le smoke test, sans dupliquer le calcul. La normalisation est
documentée : casefold Unicode puis mots ``\\w+`` ; les distances d'édition
sont additionnées avant division (WER sur les mots, CER sur les caractères).
"""

import re


def normalize(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def errors(ref, hyp) -> float:
    """Distance d'édition normalisée entre séquences ``ref`` et ``hyp``."""
    row = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        nextrow = [i]
        for j, b in enumerate(hyp, 1):
            nextrow.append(min(row[j] + 1, nextrow[-1] + 1, row[j - 1] + int(a != b)))
        row = nextrow
    return row[-1] / len(ref) if ref else 0.0
