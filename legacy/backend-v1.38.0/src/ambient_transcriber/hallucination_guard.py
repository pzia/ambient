from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path
from typing import Any

from .audio import analyze_wav
from .config import AppConfig

# Motifs volontairement étroits : crédits de sous-titrage récurrents observés avec
# Whisper sur silence/bruit. Ne jamais filtrer le mot générique "sous-titrage".
_KNOWN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "subtitle_credit_st501",
        re.compile(r"^sous\s+titrage\s+st\s*501$"),
    ),
    (
        "subtitle_credit_radio_canada",
        re.compile(r"^sous\s+titrage\s+societe\s+radio\s+canada$"),
    ),
    (
        "subtitle_credit_amara_fr",
        re.compile(r"^sous\s+titres?\s+(?:realises?\s+)?par\s+la\s+communaute\s+(?:d\s+)?amara\s+org$"),
    ),
    (
        "subtitle_credit_amara_en",
        re.compile(r"^subtitles?\s+(?:made\s+)?by\s+(?:the\s+)?amara\s+org\s+community$"),
    ),
)


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    value = value.lower().replace("’", "'")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _has_lexical_content(text: str) -> bool:
    return bool(re.search(r"[\w\d]", str(text or ""), flags=re.UNICODE))


def _pattern_id(text: str) -> str | None:
    normalized = _normalize(text)
    for pattern_id, pattern in _KNOWN_PATTERNS:
        if pattern.fullmatch(normalized):
            return pattern_id
    return None


def _avg_word_probability(segment: dict[str, Any]) -> float | None:
    values: list[float] = []
    for word in segment.get("words") or []:
        if not isinstance(word, dict) or word.get("probability") is None:
            continue
        try:
            values.append(float(word["probability"]))
        except (TypeError, ValueError):
            continue
    return sum(values) / len(values) if values else None


def _finite_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def is_whisper_engine(engine: str) -> bool:
    value = str(engine or "").lower()
    return "whisper" in value or value.startswith("local_whisper:")


def filter_response(
    cfg: AppConfig,
    *,
    response: dict[str, Any],
    audio_path: Path,
    job_payload: dict[str, Any],
    stt_engine: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Supprime uniquement les sorties Whisper manifestement non lexicales ou
    les crédits de sous-titrage connus accompagnés d'au moins un signal faible.

    Le filtre est post-STT et pré-diarisation/persistance. Il ne modifie jamais
    le WAV et retourne une copie légère du payload avec une liste d'événements
    auditables (`discarded_reason`).
    """
    guard = cfg.speech.hallucination_guard
    if not bool(guard.enabled) or not is_whisper_engine(stt_engine):
        return response, []

    raw_segments = response.get("segments") if isinstance(response, dict) else None
    segments: list[dict[str, Any]] = [dict(x) for x in raw_segments or [] if isinstance(x, dict)]
    if not segments:
        text = str(response.get("text") or "").strip()
        if text:
            segments = [{"id": 0, "start": 0.0, "end": float(response.get("duration") or 0.0), "text": text}]

    speech_frames = _finite_float(job_payload.get("speech_frames"))
    total_frames = _finite_float(job_payload.get("total_frames"))
    speech_ratio = (speech_frames / total_frames) if speech_frames is not None and total_frames and total_frames > 0 else None

    audio_metrics: dict[str, Any] | None = None

    def get_audio_metrics() -> dict[str, Any]:
        nonlocal audio_metrics
        if audio_metrics is None:
            try:
                metrics = analyze_wav(audio_path, cfg.audio.silence_rms_threshold)
                audio_metrics = {
                    "rms": float(metrics.rms),
                    "likely_silent": bool(metrics.likely_silent),
                }
            except Exception:
                audio_metrics = {"rms": None, "likely_silent": False}
        return audio_metrics

    kept: list[dict[str, Any]] = []
    discarded: list[dict[str, Any]] = []

    for segment in segments:
        text = str(segment.get("text") or "").strip()
        if not text:
            continue

        # "...", ponctuation seule, etc. n'est jamais un transcript utile.
        if bool(guard.drop_non_lexical) and not _has_lexical_content(text):
            discarded.append({
                "discarded_reason": "non_lexical_output",
                "pattern_id": None,
                "text": text[:500],
                "start": _finite_float(segment.get("start")),
                "end": _finite_float(segment.get("end")),
                "signals": {"non_lexical": True},
            })
            continue

        pattern_id = _pattern_id(text)
        if pattern_id is None:
            kept.append(segment)
            continue

        avg_word_probability = _avg_word_probability(segment)
        no_speech_prob = _finite_float(segment.get("no_speech_prob"))
        avg_logprob = _finite_float(segment.get("avg_logprob"))
        signals: dict[str, Any] = {
            "avg_word_probability": round(avg_word_probability, 4) if avg_word_probability is not None else None,
            "no_speech_prob": round(no_speech_prob, 4) if no_speech_prob is not None else None,
            "avg_logprob": round(avg_logprob, 4) if avg_logprob is not None else None,
            "speech_ratio": round(speech_ratio, 4) if speech_ratio is not None else None,
        }
        weak_reasons: list[str] = []
        if avg_word_probability is not None and avg_word_probability <= float(guard.max_avg_word_probability):
            weak_reasons.append("low_word_probability")
        if no_speech_prob is not None and no_speech_prob >= float(guard.min_no_speech_probability):
            weak_reasons.append("high_no_speech_probability")
        if avg_logprob is not None and avg_logprob <= float(guard.max_avg_logprob):
            weak_reasons.append("low_avg_logprob")
        if speech_ratio is not None and speech_ratio <= float(guard.max_speech_ratio):
            weak_reasons.append("low_vad_speech_ratio")

        # I/O WAV uniquement pour un motif connu qui n'a pas encore de signal
        # faible. Cela garde le chemin normal sans lecture supplémentaire.
        if not weak_reasons:
            metrics = get_audio_metrics()
            signals.update(metrics)
            if bool(metrics.get("likely_silent")):
                weak_reasons.append("low_audio_rms")

        if weak_reasons or not bool(guard.require_weak_signal):
            signals["weak_reasons"] = weak_reasons
            discarded.append({
                "discarded_reason": "known_whisper_hallucination",
                "pattern_id": pattern_id,
                "text": text[:500],
                "start": _finite_float(segment.get("start")),
                "end": _finite_float(segment.get("end")),
                "signals": signals,
            })
        else:
            kept.append(segment)

    if not discarded:
        return response, []

    filtered = dict(response)
    filtered["segments"] = kept
    filtered["text"] = " ".join(str(s.get("text") or "").strip() for s in kept if str(s.get("text") or "").strip()).strip()
    filtered["hallucination_guard"] = {
        "discarded_segments": len(discarded),
        "kept_segments": len(kept),
    }
    return filtered, discarded
