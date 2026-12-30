from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .config import AppConfig
from .diarization import apply_diarization_to_payload, create_diarization_backend, normalized_diarization_backend_id
from .hallucination_guard import filter_response as filter_whisper_hallucinations
from .document_export import externalize_markdown
from .stt_backends import create_stt_backend
from .storage import (
    batch_pressure,
    batch_has_completed,
    batch_has_active,
    batch_cancel_requested,
    finalize_batch_cancel,
    claim_batch_transcription,
    complete_batch_transcription,
    create_batch_transcription,
    fail_or_retry_batch_transcription,
    get_batch_transcription,
    get_session,
    list_batch_transcriptions,
    list_closed_sessions_for_batch,
    list_session_audio_archives,
    initialize_batch_progress,
    list_batch_chunk_checkpoints,
    save_batch_chunk_checkpoint,
    release_batch_retention_lease,
    renew_batch_retention_lease,
    set_session_title_if_untitled,
    connection,
)
from .util import now_iso
from .media import clip_wav_ms
from .voiceprints import (
    MODEL as PORTABLE_MODEL,
    Voiceprint,
    _ensemble_scores,
    _normalized_model_confidence,
    cosine_similarity,
    extract_voiceprint,
)


class BatchYield(RuntimeError):
    pass


class BatchCancelled(RuntimeError):
    pass


def _parse_hhmm(value: str) -> tuple[int, int]:
    text = str(value or "").strip()
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", text)
    if not match:
        raise ValueError(f"invalid_batch_window_time:{text}")
    return int(match.group(1)), int(match.group(2))


def _timezone(cfg: AppConfig):
    name = str(cfg.batch.timezone or "local").strip()
    if not name or name.lower() == "local":
        return datetime.now().astimezone().tzinfo
    try:
        return ZoneInfo(name)
    except Exception as exc:
        raise ValueError(f"invalid_batch_timezone:{name}") from exc


def _window_matches(cfg: AppConfig, windows: list[str], now: datetime | None = None, *, empty_means_open: bool) -> bool:
    normalized = [str(x).strip() for x in (windows or []) if str(x).strip()]
    if not normalized:
        return bool(empty_means_open)
    tz = _timezone(cfg)
    current = (now or datetime.now(tz)).astimezone(tz)
    minute = current.hour * 60 + current.minute
    for raw in normalized:
        if "-" not in raw:
            raise ValueError(f"invalid_batch_window:{raw}")
        left, right = raw.split("-", 1)
        sh, sm = _parse_hhmm(left)
        eh, em = _parse_hhmm(right)
        start = sh * 60 + sm
        end = eh * 60 + em
        if start == end:
            return True
        if start < end and start <= minute < end:
            return True
        if start > end and (minute >= start or minute < end):
            return True
    return False


def batch_guarded_windows(cfg: AppConfig) -> list[str]:
    configured = cfg.batch.guarded_windows
    if configured is None:
        return list(cfg.batch.windows or [])
    return list(configured or [])


def batch_schedule_mode(cfg: AppConfig, now: datetime | None = None) -> str:
    unrestricted = list(cfg.batch.unrestricted_windows or [])
    if unrestricted and _window_matches(cfg, unrestricted, now, empty_means_open=False):
        return "unrestricted"
    if _window_matches(cfg, batch_guarded_windows(cfg), now, empty_means_open=True):
        return "guarded"
    return "closed"


def batch_window_open(cfg: AppConfig, now: datetime | None = None) -> bool:
    return batch_schedule_mode(cfg, now) != "closed"


def batch_block_reason(cfg: AppConfig, pressure: dict[str, Any] | None = None, now: datetime | None = None) -> str:
    mode = batch_schedule_mode(cfg, now)
    if mode == "closed":
        return "outside_window"
    if mode == "unrestricted":
        return "none"
    pressure = pressure or batch_pressure(cfg.storage.database_path)
    if bool(cfg.batch.pause_when_live_session_open) and int(pressure.get("open_sessions", 0)) > 0:
        return "live_session_open"
    if bool(cfg.batch.require_idle_processing_queue) and int(pressure.get("processing_jobs", 0)) > 0:
        return "processing_queue_busy"
    return "none"


def _batch_stt_config(cfg: AppConfig) -> AppConfig:
    out = copy.deepcopy(cfg)
    out.speech.backend = str(cfg.batch.stt.backend or "local_whisper")
    out.speech.provider = str(cfg.batch.stt.provider or cfg.speech.provider)
    out.speech.provider_model = str(cfg.batch.stt.provider_model or "")
    out.speech.model = str(cfg.batch.stt.model or "")
    out.speech.language = str(cfg.batch.stt.language or cfg.speech.language)
    out.speech.response_format = str(cfg.batch.stt.response_format or "verbose_json")
    out.speech.local_whisper = copy.deepcopy(cfg.batch.stt.local_whisper)
    out.speech.local_moss = copy.deepcopy(cfg.batch.stt.local_moss)
    out.speech.local_vosk = copy.deepcopy(cfg.batch.stt.local_vosk)
    # Le batch est volontairement fixed : jamais de débordement provider implicite.
    out.speech.routing.mode = "fixed"
    return out


def batch_config_payload(cfg: AppConfig) -> dict[str, Any]:
    return {
        "backend": str(cfg.batch.stt.backend),
        "provider": str(cfg.batch.stt.provider),
        "provider_model": str(cfg.batch.stt.provider_model),
        "model": str(cfg.batch.stt.model),
        "language": str(cfg.batch.stt.language),
        "response_format": str(cfg.batch.stt.response_format),
        "local_whisper": {
            "runtime": cfg.batch.stt.local_whisper.runtime,
            "model": cfg.batch.stt.local_whisper.model,
            "device": cfg.batch.stt.local_whisper.device,
            "compute_type": cfg.batch.stt.local_whisper.compute_type,
            "cpu_threads": cfg.batch.stt.local_whisper.cpu_threads,
            "num_workers": cfg.batch.stt.local_whisper.num_workers,
            "beam_size": cfg.batch.stt.local_whisper.beam_size,
            "word_timestamps": cfg.batch.stt.local_whisper.word_timestamps,
        },
        "local_moss": {
            "runtime": cfg.batch.stt.local_moss.runtime,
            "model": cfg.batch.stt.local_moss.model,
            "model_path": cfg.batch.stt.local_moss.model_path,
            "device": cfg.batch.stt.local_moss.device,
            "threads": cfg.batch.stt.local_moss.threads,
        },
        "local_vosk": {
            "model_path": cfg.batch.stt.local_vosk.model_path,
            "word_timestamps": cfg.batch.stt.local_vosk.word_timestamps,
            "max_alternatives": cfg.batch.stt.local_vosk.max_alternatives,
            "sample_rate": cfg.batch.stt.local_vosk.sample_rate,
        },
        "diarization_backend": normalized_diarization_backend_id(cfg.speaker.diarization.backend),
        "speaker_backend": str(cfg.speaker.backend),
        "speaker_model": str(cfg.speaker.neural_model),
        "speaker_intra_session_recognition": bool(cfg.speaker.intra_session_recognition),
        "chunk_seconds": int(cfg.batch.chunk_seconds),
        "transcript": {
            "include_speakers": bool(cfg.batch.transcript.include_speakers),
        },
        "transcript_cleanup": {
            "enabled": bool(cfg.batch.transcript_cleanup.enabled),
            "provider": str(cfg.batch.transcript_cleanup.provider),
            "model": str(cfg.batch.transcript_cleanup.model),
            "use_context_documents": bool(cfg.batch.transcript_cleanup.use_context_documents),
            "max_input_tokens": int(cfg.batch.transcript_cleanup.max_input_tokens),
            "fallback_input_chars": int(cfg.batch.transcript_cleanup.fallback_input_chars),
        },
    }


def batch_config_hash(cfg: AppConfig) -> str:
    raw = json.dumps(batch_config_payload(cfg), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _archive_source_fingerprint(archives: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    for archive in archives:
        path = Path(str(archive.get("audio_path") or ""))
        try:
            stat = path.stat()
            mtime_ns = int(stat.st_mtime_ns)
            actual_size = int(stat.st_size)
        except OSError:
            mtime_ns = 0
            actual_size = 0
        rows.append({
            "id": int(archive["id"]),
            "started_at": archive.get("started_at"),
            "duration_ms": int(archive.get("duration_ms") or 0),
            "size_bytes": int(archive.get("size_bytes") or actual_size),
            "actual_size_bytes": actual_size,
            "mtime_ns": mtime_ns,
            "source_kind": archive.get("source_kind"),
            "source_node": archive.get("source_node"),
        })
    rows.sort(key=lambda x: (str(x.get("started_at") or ""), int(x["id"])))
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest(), rows


def enqueue_session_batch(cfg: AppConfig, session_id: int, *, force: bool = False, run_now: bool = False) -> dict[str, Any]:
    if run_now and not bool(cfg.batch.enabled):
        raise ValueError("batch_disabled")
    session = get_session(cfg.storage.database_path, session_id)
    if not session:
        raise KeyError("session")
    if str(session.get("status") or "") != "closed":
        raise ValueError("session_not_closed")
    archives = [
        a for a in list_session_audio_archives(cfg.storage.database_path, session_id)
        if str(a.get("state") or "") != "deleted" and Path(str(a.get("audio_path") or "")).is_file()
    ]
    if not archives:
        raise ValueError("session_audio_not_available")
    source_hash, source_rows = _archive_source_fingerprint(archives)
    config_hash = batch_config_hash(cfg)
    retention_lease_id = f"batch-{uuid.uuid4().hex}"
    result = create_batch_transcription(
        cfg.storage.database_path,
        batch_id=uuid.uuid4().hex,
        session_id=session_id,
        backend=str(cfg.batch.stt.backend),
        model=str(cfg.batch.stt.model or (cfg.batch.stt.local_vosk.model_path if str(cfg.batch.stt.backend).lower() == "local_vosk" else "") or cfg.batch.stt.local_whisper.model or cfg.batch.stt.local_moss.model_path or cfg.batch.stt.local_moss.model),
        language=str(cfg.batch.stt.language or cfg.speech.language),
        config_hash=config_hash,
        config=batch_config_payload(cfg),
        source_hash=source_hash,
        source={"archives": source_rows},
        retention_lease_id=retention_lease_id,
        retention_hours=max(1, int(cfg.batch.retention_hours)),
        force=force,
        run_now=run_now,
        bypassed_guards=["schedule_window", "live_session_open", "processing_queue_busy"] if run_now else [],
    )
    reused = bool(result.get("reused"))
    if str(result.get("state") or "") in {"pending", "running"}:
        chunk_ms = max(30_000, int(cfg.batch.chunk_seconds) * 1000)
        total_ms = sum(max(0, int(row.get("duration_ms") or 0)) for row in source_rows)
        chunk_count = sum(
            (max(0, int(row.get("duration_ms") or 0)) + chunk_ms - 1) // chunk_ms
            for row in source_rows if int(row.get("duration_ms") or 0) > 0
        )
        result = initialize_batch_progress(
            cfg.storage.database_path, str(result["id"]),
            audio_total_seconds=total_ms / 1000.0, chunk_count=chunk_count,
        )
        result["reused"] = reused
    return result


def enqueue_all_closed_sessions(cfg: AppConfig, *, force: bool = False, limit: int | None = None) -> dict[str, Any]:
    # ``limit`` borne les nouvelles créations, pas le nombre de sessions inspectées :
    # sinon un historique déjà traité en tête de liste empêcherait d'atteindre les
    # sessions plus anciennes jamais batchées.
    create_limit = max(1, int(limit or cfg.batch.max_enqueue_per_scan))
    sessions = list_closed_sessions_for_batch(cfg.storage.database_path, limit=100000)
    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for session in sessions:
        if len(created) >= create_limit:
            break
        sid = int(session["id"])
        if not force and batch_has_active(cfg.storage.database_path, sid):
            skipped.append({"session_id": sid, "reason": "already_active"})
            continue
        if (not force and not bool(cfg.batch.auto_reprocess_completed_sessions)
                and batch_has_completed(cfg.storage.database_path, sid)):
            skipped.append({"session_id": sid, "reason": "already_completed"})
            continue
        try:
            item = enqueue_session_batch(cfg, sid, force=force)
            if item.get("reused"):
                skipped.append({"session_id": sid, "reason": "already_queued_or_completed", "batch_id": item.get("id")})
            else:
                created.append(item)
        except ValueError as exc:
            skipped.append({"session_id": sid, "reason": str(exc)})
    return {"created": created, "skipped": skipped, "created_count": len(created), "skipped_count": len(skipped)}


def batch_status(cfg: AppConfig) -> dict[str, Any]:
    pressure = batch_pressure(cfg.storage.database_path)
    jobs = list_batch_transcriptions(cfg.storage.database_path, limit=20)
    config_path = cfg.loaded_config_path
    current_mtime = None
    if config_path is not None:
        try:
            current_mtime = config_path.stat().st_mtime_ns
        except OSError:
            current_mtime = None
    active_mode = batch_schedule_mode(cfg)
    guarded = batch_guarded_windows(cfg)
    unrestricted = list(cfg.batch.unrestricted_windows or [])
    return {
        "enabled": bool(cfg.batch.enabled),
        "auto_enqueue_closed_sessions": bool(cfg.batch.auto_enqueue_closed_sessions),
        "auto_reprocess_completed_sessions": bool(cfg.batch.auto_reprocess_completed_sessions),
        "window_open": active_mode != "closed",
        # Compatibilité API 1.18 : windows continue à refléter la plage protégée effective.
        "windows": guarded,
        "schedule": {
            "guarded_windows": guarded,
            "unrestricted_windows": unrestricted,
            "active_mode": active_mode,
            "block_reason": batch_block_reason(cfg, pressure),
            "legacy_windows_in_use": cfg.batch.guarded_windows is None,
        },
        "timezone": str(cfg.batch.timezone),
        "pause_when_live_session_open": bool(cfg.batch.pause_when_live_session_open),
        "require_idle_processing_queue": bool(cfg.batch.require_idle_processing_queue),
        "pressure": pressure,
        "stt": batch_config_payload(cfg),
        "config_source": {
            "path": str(config_path) if config_path is not None else None,
            "loaded_at": cfg.loaded_config_at,
            "loaded_mtime_ns": cfg.loaded_config_mtime_ns,
            "current_mtime_ns": current_mtime,
            "stale": bool(cfg.loaded_config_mtime_ns is not None and current_mtime is not None and cfg.loaded_config_mtime_ns != current_mtime),
        },
        "recent": jobs,
    }



def _session_ms(value: str, session_start: str) -> int:
    return max(0, round((datetime.fromisoformat(value).timestamp() - datetime.fromisoformat(session_start).timestamp()) * 1000))


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)).strip()


def _similar(left: str, right: str) -> float:
    a, b = _norm_text(left), _norm_text(right)
    if not a or not b:
        return 0.0
    if min(len(a), len(b)) >= 12 and (a in b or b in a):
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _extract_voiceprints(cfg: AppConfig, audio_path: Path, start_s: float, end_s: float) -> list[Voiceprint]:
    out: list[Voiceprint] = []
    backend = str(cfg.speaker.backend or "portable").lower()
    portable = extract_voiceprint(audio_path, start_s=start_s, end_s=end_s)
    if portable is not None and portable.quality >= float(cfg.speaker.min_quality) and backend in {"portable", "hybrid"}:
        out.append(portable)
    if backend in {"neural", "hybrid"}:
        try:
            from .speaker_neural import extract_neural_voiceprint
            neural = extract_neural_voiceprint(
                audio_path,
                start_s=start_s,
                end_s=end_s,
                model=str(cfg.speaker.neural_model),
                allow_download=bool(cfg.speaker.neural_allow_download),
            )
        except Exception:
            neural = None
        if neural is not None and neural.quality >= float(cfg.speaker.min_quality):
            out.append(neural)
    return out


class _BatchSpeakerClusterer:
    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.refs: dict[str, dict[str, list[list[float]]]] = {}
        self.prior_clusters: dict[str, list[str]] = {}
        self.next_index = 1

    def _new(self) -> str:
        label = f"S{self.next_index}"
        self.next_index += 1
        self.refs.setdefault(label, {})
        return label

    def snapshot(self) -> dict[str, Any]:
        return {
            "refs": copy.deepcopy(self.refs),
            "prior_clusters": copy.deepcopy(self.prior_clusters),
            "next_index": int(self.next_index),
        }

    def restore(self, payload: dict[str, Any] | None) -> None:
        data = payload if isinstance(payload, dict) else {}
        refs = data.get("refs")
        priors = data.get("prior_clusters")
        if isinstance(refs, dict):
            self.refs = copy.deepcopy(refs)
        if isinstance(priors, dict):
            self.prior_clusters = copy.deepcopy(priors)
        try:
            self.next_index = max(1, int(data.get("next_index") or self.next_index))
        except (TypeError, ValueError):
            pass

    def _scores(self, voiceprints: list[Voiceprint]) -> list[tuple[str, float]]:
        by_cluster: dict[str, list[tuple[float, float]]] = {}
        for vp in voiceprints:
            is_neural = vp.model.startswith("speakeronnx:")
            proposed = float(self.cfg.speaker.neural_proposed_match_threshold if is_neural else self.cfg.speaker.proposed_match_threshold)
            auto = float(self.cfg.speaker.neural_auto_match_threshold if is_neural else self.cfg.speaker.auto_match_threshold)
            weight = float(self.cfg.speaker.neural_weight if is_neural else (1.0 - self.cfg.speaker.neural_weight if len(voiceprints) > 1 else 1.0))
            for cluster, models in self.refs.items():
                refs = models.get(vp.model) or []
                if not refs:
                    continue
                raw_scores = sorted((cosine_similarity(vp.vector, ref) for ref in refs), reverse=True)[:3]
                if not raw_scores:
                    continue
                raw = sum(raw_scores) / len(raw_scores)
                norm = _normalized_model_confidence(raw, proposed, auto)
                by_cluster.setdefault(cluster, []).append((norm, max(0.05, weight)))
        result: list[tuple[str, float]] = []
        for cluster, parts in by_cluster.items():
            total = sum(w for _, w in parts)
            score = sum(s * w for s, w in parts) / max(1e-9, total)
            if len(parts) > 1:
                score = min(1.0, score + 0.025)
            result.append((cluster, float(score)))
        return sorted(result, key=lambda x: x[1], reverse=True)

    def assign(self, voiceprints: list[Voiceprint], raw_prior: str | None) -> tuple[str, float, str]:
        raw = str(raw_prior or "").strip() or None
        scores = self._scores(voiceprints) if voiceprints else []
        best_cluster, best_score = scores[0] if scores else (None, -1.0)
        second = scores[1][1] if len(scores) > 1 else -1.0
        margin = best_score - second if best_cluster is not None else 0.0
        score_map = dict(scores)
        if best_cluster is not None and best_score >= float(self.cfg.speaker.intra_session_match_confidence) and margin >= float(self.cfg.speaker.intra_session_match_margin):
            cluster, confidence, reason = best_cluster, best_score, "acoustic-session-match"
        else:
            candidates = self.prior_clusters.get(raw or "", []) if raw else []
            fallback = candidates[-1] if candidates else None
            if fallback and fallback in score_map and score_map[fallback] > float(self.cfg.speaker.intra_session_split_confidence):
                cluster, confidence, reason = fallback, float(score_map[fallback]), "acoustic-abstain-provider-prior"
            elif fallback and not voiceprints and len(candidates) == 1:
                cluster, confidence, reason = fallback, 0.25, "provider-prior-no-acoustic"
            else:
                cluster = self._new()
                confidence = 0.5 if not scores else max(0.0, min(1.0, 1.0 - max(0.0, best_score)))
                reason = "acoustic-session-bootstrap" if not scores else "acoustic-session-new-speaker"
        if raw:
            self.prior_clusters.setdefault(raw, [])
            if cluster not in self.prior_clusters[raw]:
                self.prior_clusters[raw].append(cluster)
        for vp in voiceprints:
            refs = self.refs.setdefault(cluster, {}).setdefault(vp.model, [])
            refs.append(list(vp.vector))
            if len(refs) > 8:
                del refs[:-8]
        return cluster, float(confidence), reason


def _profile_match(cfg: AppConfig, voiceprints: list[Voiceprint]) -> tuple[int | None, float, str]:
    if not voiceprints:
        return None, 0.0, "voiceprint-unresolved"
    scores = _ensemble_scores(
        cfg.storage.database_path,
        voiceprints,
        excluded_profile_ids=set(),
        max_refs_per_device=int(cfg.speaker.max_matching_refs_per_device),
        portable_proposed=float(cfg.speaker.proposed_match_threshold),
        portable_auto=float(cfg.speaker.auto_match_threshold),
        neural_proposed=float(cfg.speaker.neural_proposed_match_threshold),
        neural_auto=float(cfg.speaker.neural_auto_match_threshold),
        neural_weight=float(cfg.speaker.neural_weight),
    )
    if not scores:
        return None, 0.0, "voiceprint-unresolved"
    best_id, best, evidence = scores[0]
    second = scores[1][1] if len(scores) > 1 else -1.0
    margin = best - second
    auto_cut = 0.80 if int(evidence.get("model_count") or 0) > 1 else 0.84
    if best >= auto_cut and margin >= float(cfg.speaker.auto_match_margin):
        return int(best_id), float(best), "voiceprint-batch-auto"
    return None, float(max(0.0, best)), "voiceprint-batch-unresolved"


def _speaker_names(db_path: Path, profile_ids: set[int]) -> dict[int, str]:
    if not profile_ids:
        return {}
    from .storage import connection
    marks = ",".join("?" for _ in profile_ids)
    with connection(db_path) as con:
        rows = con.execute(f"SELECT id,display_name FROM speaker_profiles WHERE id IN ({marks})", tuple(sorted(profile_ids))).fetchall()
    return {int(r["id"]): str(r["display_name"] or "").strip() for r in rows if str(r["display_name"] or "").strip()}


def _format_ms(ms: int) -> str:
    sec = max(0, int(ms)) // 1000
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


_TITLE_STOPWORDS = {
    "alors","apres","avec","avant","avoir","bonjour","bonsoir","cela","comme","dans","des","donc","elle","elles","encore",
    "entre","est","etait","etre","fait","faire","fois","ici","ils","juste","mais","meme","merci","moi","nous","notre","oui",
    "parce","pas","peut","plus","pour","quand","que","quel","quelle","qui","quoi","sans","ses","son","sur","tres","une","vous",
    "votre","voila","tout","toute","tous","aux","les","leur","leurs","cet","cette","ces","mon","mes","ton","tes","du","de","la",
    "le","un","au","aux","en","on","je","tu","il","ne","se","ce","ca","ça","y","a","ai","as","suis","sommes","sont"
}


def _auto_title_from_segments(segments: list[dict[str, Any]], *, max_words: int = 4) -> str | None:
    """Titre déterministe, non bloquant, calculé sur l'ensemble du transcript batch."""
    text = " ".join(str(x.get("text") or "") for x in segments)
    tokens = [x for x in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'-]{2,}", text.lower()) if x not in _TITLE_STOPWORDS]
    if not tokens:
        fallback = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][^\s,.!?;:]{1,}", text)[:8]
        return " ".join(fallback).strip().capitalize() or None
    counts = Counter(tokens)
    first: dict[str, int] = {}
    for idx, token in enumerate(tokens):
        first.setdefault(token, idx)
    ranked = sorted(counts, key=lambda t: (-counts[t], first[t], t))[:max_words]
    if not ranked:
        return None
    if len(ranked) == 1:
        return ranked[0].capitalize()
    if len(ranked) == 2:
        return f"{ranked[0].capitalize()} et {ranked[1]}"
    return ", ".join([ranked[0].capitalize(), *ranked[1:-1]]) + f" et {ranked[-1]}"


def compare_batch_to_live(db_path: Path, batch_id: str) -> dict[str, Any]:
    job = get_batch_transcription(db_path, batch_id, include_segments=True)
    if not job:
        raise KeyError("batch_transcription")
    session_id = int(job["session_id"])
    with connection(db_path) as con:
        live_rows = con.execute(
            """SELECT id,started_at_ms,ended_at_ms,COALESCE(refined_text,final_text,raw_text,'') text
               FROM segments WHERE session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0
               ORDER BY started_at_ms,id""", (session_id,)
        ).fetchall()
    live_text = " ".join(str(r["text"] or "").strip() for r in live_rows if str(r["text"] or "").strip())
    batch_text = " ".join(str(r.get("text") or "").strip() for r in job.get("segments", []) if str(r.get("text") or "").strip())
    live_words = re.findall(r"\w+", live_text.lower(), flags=re.UNICODE)
    batch_words = re.findall(r"\w+", batch_text.lower(), flags=re.UNICODE)
    matcher = difflib.SequenceMatcher(None, live_words, batch_words)
    opcodes = matcher.get_opcodes()
    changes=[]
    edit_distance=0
    for tag,i1,i2,j1,j2 in opcodes:
        if tag == "equal":
            continue
        if tag == "replace":
            edit_distance += max(i2-i1, j2-j1)
        elif tag == "delete":
            edit_distance += i2-i1
        else:
            edit_distance += j2-j1
        if len(changes) < 100:
            changes.append({
                "type": tag,
                "live": " ".join(live_words[i1:i2]),
                "batch": " ".join(batch_words[j1:j2]),
                "live_range": [i1,i2],
                "batch_range": [j1,j2],
            })
    denom=max(1,len(live_words),len(batch_words))
    change_count=sum(1 for x in opcodes if x[0] != "equal")
    return {
        "batch_id": batch_id, "session_id": session_id, "batch_state": job.get("state"),
        "live_word_count": len(live_words), "batch_word_count": len(batch_words),
        "word_edit_distance": edit_distance, "word_agreement": max(0.0, 1.0-edit_distance/denom),
        "change_count": change_count,
        "changes": changes, "changes_truncated": change_count > len(changes),
        "can_promote": job.get("state") == "completed" and bool(batch_words),
    }


def _render_markdown(
    session: dict[str, Any],
    job: dict[str, Any],
    segments: list[dict[str, Any]],
    engine_name: str,
    db_path: Path,
    *,
    include_speakers: bool = True,
) -> str:
    names = _speaker_names(db_path, {int(x["speaker_profile_id"]) for x in segments if x.get("speaker_profile_id") is not None})
    title = str(session.get("title") or f"Session {session['id']}").strip()
    lines = [
        f"# {title}",
        "",
        "> Transcription batch indépendante de la transcription live.",
        f"> Moteur : `{engine_name}` · générée le {now_iso()}",
        "",
    ]
    last_speaker: str | None = None
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        if include_speakers:
            pid = seg.get("speaker_profile_id")
            speaker = names.get(int(pid)) if pid is not None else None
            speaker = speaker or str(seg.get("speaker_cluster") or seg.get("raw_speaker") or "Interlocuteur")
            if speaker != last_speaker:
                lines.extend([f"## {_format_ms(int(seg.get('started_at_ms') or 0))} — {speaker}", ""])
                last_speaker = speaker
        lines.extend([text, ""])
    return "\n".join(lines).rstrip() + "\n"


def _is_duplicate(existing: list[dict[str, Any]], candidate: dict[str, Any], threshold: float) -> bool:
    start = int(candidate["started_at_ms"])
    end = int(candidate["ended_at_ms"])
    for other in reversed(existing[-80:]):
        if int(other["ended_at_ms"]) < start - 1800:
            break
        if int(other["started_at_ms"]) > end + 1800:
            continue
        if str(other.get("source_node") or "") == str(candidate.get("source_node") or ""):
            continue
        if _similar(str(other.get("text") or ""), str(candidate.get("text") or "")) >= threshold:
            return True
    return False


def execute_batch_transcription(
    cfg: AppConfig,
    batch_id: str,
    *,
    should_yield: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    job = get_batch_transcription(cfg.storage.database_path, batch_id)
    if not job:
        raise KeyError("batch_transcription")
    if batch_cancel_requested(cfg.storage.database_path, batch_id):
        raise BatchCancelled("batch_cancelled")
    session = get_session(cfg.storage.database_path, int(job["session_id"]))
    if not session:
        raise KeyError("session")
    if str(session.get("status") or "") != "closed":
        raise ValueError("session_not_closed")

    batch_cfg = _batch_stt_config(cfg)
    backend = create_stt_backend(batch_cfg)
    if not backend.ready():
        raise RuntimeError("batch_stt_backend_not_ready")
    diarizer = create_diarization_backend(cfg)
    diarization_enabled = normalized_diarization_backend_id(cfg.speaker.diarization.backend) != "off"
    if diarization_enabled and not diarizer.ready() and bool(cfg.speaker.diarization.required):
        raise RuntimeError("batch_diarization_backend_not_ready")

    archives = [
        a for a in list_session_audio_archives(cfg.storage.database_path, int(job["session_id"]))
        if str(a.get("state") or "") != "deleted" and Path(str(a.get("audio_path") or "")).is_file()
    ]
    if not archives:
        raise ValueError("session_audio_not_available")
    archives.sort(key=lambda x: (str(x.get("started_at") or ""), int(x["id"])))

    chunk_ms = max(30_000, int(cfg.batch.chunk_seconds) * 1000)
    total_ms = sum(max(0, int(a.get("duration_ms") or 0)) for a in archives)
    chunk_count = sum(
        (max(0, int(a.get("duration_ms") or 0)) + chunk_ms - 1) // chunk_ms
        for a in archives if int(a.get("duration_ms") or 0) > 0
    )
    initialize_batch_progress(
        cfg.storage.database_path,
        batch_id,
        audio_total_seconds=total_ms / 1000.0,
        chunk_count=chunk_count,
    )

    checkpoints = {
        (int(item["archive_id"]), int(item["clip_start_ms"]), int(item["clip_end_ms"])): item
        for item in list_batch_chunk_checkpoints(cfg.storage.database_path, batch_id)
    }
    clusterer = _BatchSpeakerClusterer(cfg)
    output: list[dict[str, Any]] = []
    warnings: list[str] = []

    with tempfile.TemporaryDirectory(prefix="ambient-batch-") as td:
        root = Path(td)
        for archive in archives:
            src = Path(str(archive.get("audio_path") or ""))
            archive_id = int(archive["id"])
            total_archive_ms = max(0, int(archive.get("duration_ms") or 0))
            if total_archive_ms <= 0:
                continue
            archive_base_ms = _session_ms(str(archive["started_at"]), str(session["started_at"]))
            for clip_start in range(0, total_archive_ms, chunk_ms):
                if batch_cancel_requested(cfg.storage.database_path, batch_id):
                    raise BatchCancelled("batch_cancelled")
                if should_yield and should_yield():
                    raise BatchYield("batch_yield_to_live")
                clip_end = min(total_archive_ms, clip_start + chunk_ms)
                checkpoint = checkpoints.get((archive_id, clip_start, clip_end))
                if checkpoint is not None:
                    saved_segments = checkpoint.get("segments") or []
                    if isinstance(saved_segments, list):
                        output.extend(dict(x) for x in saved_segments if isinstance(x, dict))
                    saved_warnings = checkpoint.get("warnings") or []
                    if isinstance(saved_warnings, list):
                        warnings.extend(str(x) for x in saved_warnings)
                    clusterer.restore(checkpoint.get("cluster_state"))
                    continue

                audio = src
                if clip_start > 0 or clip_end < total_archive_ms:
                    audio = root / f"{archive_id}-{clip_start}-{clip_end}.wav"
                    clip_wav_ms(src, audio, clip_start, clip_end)

                chunk_started = time.perf_counter()
                warning_start = len(warnings)
                chunk_output: list[dict[str, Any]] = []
                response = backend.transcribe(
                    audio,
                    model=batch_cfg.speech.model,
                    language=batch_cfg.speech.language,
                    response_format=batch_cfg.speech.response_format,
                )
                if batch_cancel_requested(cfg.storage.database_path, batch_id):
                    raise BatchCancelled("batch_cancelled")
                response, discarded = filter_whisper_hallucinations(
                    batch_cfg, response=response, audio_path=audio, job_payload={}, stt_engine=backend.engine_name()
                )
                if discarded:
                    warnings.append(f"hallucination-guard:{len(discarded)}")
                if diarization_enabled:
                    try:
                        intervals = diarizer.diarize(audio)
                        response = apply_diarization_to_payload(response, intervals)
                    except Exception as exc:
                        if bool(cfg.speaker.diarization.required):
                            raise
                        warnings.append(f"diarization:{exc}")
                api_segments = [
                    x for x in (response.get("segments") or [])
                    if isinstance(x, dict) and str(x.get("text") or "").strip()
                ]
                for api_seg in api_segments:
                    try:
                        local_start_s = float(api_seg.get("start") or 0.0)
                        local_end_s = float(api_seg.get("end") or local_start_s)
                    except (TypeError, ValueError):
                        continue
                    text = str(api_seg.get("text") or "").strip()
                    if not text:
                        continue
                    global_start = archive_base_ms + clip_start + round(local_start_s * 1000)
                    global_end = archive_base_ms + clip_start + round(local_end_s * 1000)
                    raw_prior = str(api_seg.get("speaker") or api_seg.get("diarization_speaker") or "").strip() or None
                    voiceprints = _extract_voiceprints(cfg, audio, local_start_s, local_end_s) if bool(cfg.speaker.enabled) else []
                    cluster, cluster_confidence, cluster_reason = clusterer.assign(voiceprints, raw_prior)
                    profile_id, profile_confidence, profile_method = (
                        _profile_match(cfg, voiceprints) if bool(cfg.speaker.enabled)
                        else (None, 0.0, "disabled")
                    )
                    row = {
                        "archive_id": archive_id,
                        "started_at_ms": max(0, int(global_start)),
                        "ended_at_ms": max(int(global_start), int(global_end)),
                        "text": text,
                        "raw_speaker": raw_prior,
                        "speaker_cluster": cluster,
                        "speaker_cluster_confidence": cluster_confidence,
                        "speaker_cluster_reason": cluster_reason,
                        "speaker_profile_id": profile_id,
                        "speaker_confidence": profile_confidence,
                        "speaker_match_method": profile_method,
                        "stt_engine": backend.engine_name(),
                        "source_kind": str(archive.get("source_kind") or "retained-audio"),
                        "source_node": str(archive.get("source_node") or "retained-audio"),
                    }
                    if bool(cfg.daemon.deduplicate_cross_source) and _is_duplicate(
                        output, row, float(cfg.daemon.deduplicate_similarity)
                    ):
                        continue
                    output.append(row)
                    chunk_output.append(row)

                processing_seconds = max(0.0, time.perf_counter() - chunk_started)
                save_batch_chunk_checkpoint(
                    cfg.storage.database_path,
                    batch_id,
                    archive_id=archive_id,
                    clip_start_ms=clip_start,
                    clip_end_ms=clip_end,
                    segments=chunk_output,
                    warnings=warnings[warning_start:],
                    cluster_state=clusterer.snapshot(),
                    processing_seconds=processing_seconds,
                    stt_engine=backend.engine_name(),
                )

    output.sort(key=lambda x: (int(x["started_at_ms"]), int(x["ended_at_ms"])))
    # Enrichissement non bloquant : un batch peut nommer une session restée « Sans titre »,
    # mais ne remplace jamais un titre utilisateur/existant.
    try:
        generated_title = _auto_title_from_segments(output)
        if generated_title:
            title_result = set_session_title_if_untitled(
                cfg.storage.database_path, int(job["session_id"]), generated_title
            )
            if title_result.get("updated"):
                session = get_session(cfg.storage.database_path, int(job["session_id"])) or session
    except Exception as exc:
        warnings.append(f"auto-title:{exc}")
    markdown = _render_markdown(
        session, job, output, backend.engine_name(), cfg.storage.database_path,
        include_speakers=bool(cfg.batch.transcript.include_speakers),
    )
    filename = f"transcription-batch-{str(batch_id)[:8]}.md"
    result = complete_batch_transcription(
        cfg.storage.database_path,
        batch_id=batch_id,
        segments=output,
        markdown=markdown,
        filename=filename,
        engine_name=backend.engine_name(),
        warnings=warnings,
        cleanup_enabled=bool(cfg.batch.transcript_cleanup.enabled),
    )
    try:
        result["externalization"] = externalize_markdown(
            cfg, int(job["session_id"]), document_type="batch_transcript", markdown=markdown
        )
    except (OSError, ValueError) as exc:
        warnings.append(f"document-export:{exc}")
        result["externalization"] = {"enabled": bool(cfg.documents.export.enabled), "written": False, "path": None, "error": str(exc)}
    release_batch_retention_lease(cfg.storage.database_path, batch_id)
    return result


def run_one_pending_batch(
    cfg: AppConfig,
    *,
    should_yield: Callable[[], bool] | None = None,
    run_now_only: bool = False,
    normal_only: bool = False,
) -> dict[str, Any] | None:
    job = claim_batch_transcription(
        cfg.storage.database_path, run_now_only=run_now_only, normal_only=normal_only
    )
    if not job:
        return None
    batch_id = str(job["id"])
    effective_yield = None if bool(job.get("run_now")) else should_yield
    try:
        return execute_batch_transcription(cfg, batch_id, should_yield=effective_yield)
    except BatchCancelled:
        result = finalize_batch_cancel(cfg.storage.database_path, batch_id)
        result["cancelled"] = True
        return result
    except BatchYield as exc:
        fail_or_retry_batch_transcription(
            cfg.storage.database_path,
            batch_id,
            error=str(exc),
            max_attempts=max(1, int(cfg.batch.max_attempts)),
            yielded=True,
        )
        renew_batch_retention_lease(cfg.storage.database_path, batch_id, max(1, int(cfg.batch.retention_hours)))
        return {"id": batch_id, "state": "pending", "yielded": True}
    except Exception as exc:
        if batch_cancel_requested(cfg.storage.database_path, batch_id):
            result = finalize_batch_cancel(cfg.storage.database_path, batch_id)
            result["cancelled"] = True
            return result
        state = fail_or_retry_batch_transcription(
            cfg.storage.database_path,
            batch_id,
            error=str(exc),
            max_attempts=max(1, int(cfg.batch.max_attempts)),
            yielded=False,
        )
        if state == "failed":
            release_batch_retention_lease(cfg.storage.database_path, batch_id)
        else:
            renew_batch_retention_lease(cfg.storage.database_path, batch_id, max(1, int(cfg.batch.retention_hours)))
        raise

