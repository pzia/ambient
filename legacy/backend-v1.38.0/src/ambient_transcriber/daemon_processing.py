from __future__ import annotations

import difflib
import logging
import re
import threading
from pathlib import Path
from typing import Any

from .config import AppConfig
from .daemon_state import DaemonState
from .diarization import DiarizationBackend, apply_diarization_to_payload, create_diarization_backend
from .hallucination_guard import filter_response as filter_whisper_hallucinations
from .observability import log_event, logger
from .providers import ProviderError
from .reprocessing import execute_audio_reprocess
from .storage import (
    add_session_event, claim_job, defer_job, fail_job, fail_job_missing_audio, finish_job,
    get_audio_reprocess_job, get_session, get_stt_mode, insert_transcription, mark_duplicate,
    protect_pending_speech_jobs, recent_cross_source_segments, recent_same_source_segments,
    reconcile_session_speakers, update_audio_reprocess_job, finalize_audio_reprocess_cancel, update_stt_comparison_job,
)
from .stt_backends import STTBackend
from .stt_comparison import execute_stt_comparison_job
from .stt_routing import HybridSTTRouter
from .voiceprints import process_transcription_voiceprints

LOG = logger("daemon.processing")


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)).strip()

class ProcessingWorker(threading.Thread):
    def __init__(self, cfg: AppConfig, stop_event: threading.Event, state: DaemonState, provider: STTBackend, diarizer: DiarizationBackend | None = None, router: HybridSTTRouter | None = None) -> None:
        super().__init__(daemon=True)
        self.cfg = cfg
        self.stop_event = stop_event
        self.state = state
        self.provider = provider
        self.diarizer = diarizer or create_diarization_backend(cfg)
        self.router = router or HybridSTTRouter(cfg, provider)

    def _engine_name(self) -> str:
        method = getattr(self.provider, "engine_name", None)
        if callable(method):
            try:
                value = method()
                if isinstance(value, str) and value.strip():
                    return value.strip()
            except Exception:
                pass
        return self.cfg.speech.model or "provider"

    def _diarize_if_needed(self, audio_path: Path, response: dict[str, Any]) -> dict[str, Any]:
        # V1.25: external diarization is allowed even when the STT already emits
        # speaker labels. It is used to refine turn boundaries; native labels are
        # preserved inside apply_diarization_to_payload() only as weak priors.
        selected = str(self.cfg.speaker.diarization.backend or "off").strip().lower()
        if selected in {"", "off", "none", "disabled"}:
            return response
        if not self.diarizer.ready():
            self.state.set("diarization_backend", self.diarizer.snapshot())
            if self.cfg.speaker.diarization.required:
                raise ProviderError(f"Diarisation requise indisponible: {self.diarizer.snapshot().get('last_error')}", kind="configuration")
            return response
        try:
            intervals = self.diarizer.diarize(audio_path)
            enriched = apply_diarization_to_payload(response, intervals)
            self.state.set("diarization_backend", self.diarizer.snapshot())
            return enriched
        except ProviderError:
            self.state.set("diarization_backend", self.diarizer.snapshot())
            if self.cfg.speaker.diarization.required:
                raise
            return response

    @staticmethod
    def _text_similarity(left: str, right: str) -> float:
        if not left or not right:
            return 0.0
        if min(len(left), len(right)) >= 12 and (left in right or right in left):
            return 1.0
        return difflib.SequenceMatcher(None, left, right).ratio()

    def _deduplicate(self, session_id: int, inserted_ids: list[int], payload: dict[str, Any]) -> None:
        if not inserted_ids:
            return
        session = get_session(self.cfg.storage.database_path, session_id)
        if not session:
            return
        index = {int(s["id"]): s for s in session["segments"]}
        leading_overlap_ms = max(0, int(payload.get("leading_overlap_ms") or 0))
        for segment_id in inserted_ids:
            current = index.get(segment_id)
            if not current or current.get("is_duplicate"):
                continue
            text = _normalize_text(str(current.get("final_text") or current.get("raw_text") or ""))
            if len(text) < 8:
                continue

            # 1) Déduplication entre deux chunks successifs du même stream lorsqu'un
            # overlap a été injecté à la coupure forcée. On ne l'applique jamais
            # hors overlap, afin de ne pas supprimer une répétition réellement dite.
            if leading_overlap_ms > 0:
                same_candidates = recent_same_source_segments(
                    self.cfg.storage.database_path,
                    session_id=session_id,
                    source_node=str(current.get("source_node") or ""),
                    started_at_ms=int(current["started_at_ms"]),
                    ended_at_ms=int(current["ended_at_ms"]),
                    exclude_ids=inserted_ids,
                    margin_ms=leading_overlap_ms + 750,
                )
                matched = False
                for candidate in same_candidates:
                    other = _normalize_text(str(candidate.get("text") or ""))
                    if len(other) < 8:
                        continue
                    if self._text_similarity(text, other) < self.cfg.daemon.deduplicate_similarity:
                        continue
                    mark_duplicate(self.cfg.storage.database_path, segment_id, int(candidate["id"]))
                    self.state.inc("duplicates")
                    matched = True
                    break
                if matched:
                    continue

            # 2) Écho / même parole captée sur deux nodes différents.
            if not self.cfg.daemon.deduplicate_cross_source:
                continue
            candidates = recent_cross_source_segments(
                self.cfg.storage.database_path,
                session_id=session_id,
                source_node=str(current.get("source_node") or ""),
                around_ms=int(current["started_at_ms"]),
                window_ms=5000,
            )
            for candidate in candidates:
                other = _normalize_text(str(candidate.get("text") or ""))
                if len(other) < 8:
                    continue
                if self._text_similarity(text, other) < self.cfg.daemon.deduplicate_similarity:
                    continue
                if current["source_kind"] == "system-monitor" and candidate["source_kind"] == "microphone":
                    mark_duplicate(self.cfg.storage.database_path, int(candidate["id"]), segment_id)
                else:
                    mark_duplicate(self.cfg.storage.database_path, segment_id, int(candidate["id"]))
                self.state.inc("duplicates")
                break

    def run(self) -> None:
        while not self.stop_event.is_set():
            stt_mode = get_stt_mode(self.cfg.storage.database_path)
            self.state.set("stt_mode", stt_mode)
            if stt_mode == "record-only":
                self.stop_event.wait(0.5)
                continue
            job = claim_job(self.cfg.storage.database_path)
            if not job:
                self.stop_event.wait(0.35)
                continue
            payload = job["payload"]
            needs_stt = str(job.get("job_type") or "") != "stt_comparison"
            if str(job.get("job_type") or "") == "audio_reprocess":
                rj=get_audio_reprocess_job(self.cfg.storage.database_path,str(payload.get("reprocess_job_id") or ""))
                external_diarizer=str(self.cfg.speaker.diarization.backend or "off").lower() not in {"off","none","disabled",""}
                if rj and str((rj.get("request") or {}).get("processing") or "") == "diarization" and external_diarizer:
                    needs_stt = False
            if needs_stt and not self.router.ready():
                self.state.set("provider", self.provider.snapshot())
                self.state.set("stt_backend", self.provider.snapshot())
                self.state.set("stt_routing", self.router.snapshot())
                defer_job(self.cfg.storage.database_path,int(job["id"]),"STT backend/router not ready",delay_seconds=1.0,preserve_attempt=True)
                self.stop_event.wait(0.5)
                continue
            if str(job.get("job_type") or "") == "audio_reprocess":
                reprocess_id=str(payload.get("reprocess_job_id") or "")
                try:
                    execute_audio_reprocess(self.cfg,self.provider,self.diarizer,reprocess_id,engine_name=self._engine_name()+":reprocess")
                    current = get_audio_reprocess_job(self.cfg.storage.database_path, reprocess_id) or {}
                    if str(current.get("state") or "") == "cancelled":
                        continue
                    finish_job(self.cfg.storage.database_path,int(job["id"]))
                    self.state.inc("transcriptions")
                except Exception as exc:
                    current = get_audio_reprocess_job(self.cfg.storage.database_path, reprocess_id) or {}
                    if str(current.get("state") or "") in {"cancelling","cancelled"}:
                        try:
                            finalize_audio_reprocess_cancel(self.cfg.storage.database_path, reprocess_id)
                        except Exception:
                            pass
                        continue
                    update_audio_reprocess_job(self.cfg.storage.database_path,reprocess_id,state="failed",last_error=str(exc),completed=True)
                    fail_job(self.cfg.storage.database_path,int(job["id"]),str(exc),max_attempts=1)
                    self.state.error(f"reprocess {reprocess_id}: {exc}")
                continue
            if str(job.get("job_type") or "") == "stt_comparison":
                comparison_id = str(payload.get("comparison_job_id") or "")
                try:
                    execute_stt_comparison_job(self.cfg, comparison_id, active_backend=self.provider)
                    finish_job(self.cfg.storage.database_path, int(job["id"]))
                except Exception as exc:
                    update_stt_comparison_job(self.cfg.storage.database_path, comparison_id, state="failed", last_error=str(exc), completed=True)
                    fail_job(self.cfg.storage.database_path, int(job["id"]), str(exc), max_attempts=1)
                    self.state.error(f"stt comparison {comparison_id}: {exc}")
                continue
            audio_path = Path(str(payload.get("audio_path", "")))
            log_event(LOG, logging.INFO, "job-started", job_id=int(job["id"]), session_id=job.get("session_id"),
                      attempts=job.get("attempts"), audio_path=str(audio_path), input_duration_ms=payload.get("asr_input_duration_ms"))
            try:
                if not audio_path.is_file():
                    fail_job_missing_audio(self.cfg.storage.database_path, int(job["id"]), str(audio_path))
                    self.state.inc("missing_audio_jobs")
                    self.state.error(f"job {job['id']}: audio temporaire absent: {audio_path}")
                    if job.get("session_id"):
                        add_session_event(self.cfg.storage.database_path, session_id=int(job["session_id"]),
                            stream_id=int(payload["stream_id"]) if payload.get("stream_id") is not None else None,
                            event_type="audio_gap", detail={"reason":"missing-audio","job_id":int(job["id"]),"audio_path":str(audio_path)})
                    log_event(LOG, logging.ERROR, "job-missing-audio", job_id=int(job["id"]), session_id=job.get("session_id"), audio_path=str(audio_path))
                    continue
                response, selected_backend, routing_info, provider_latency_ms = self.router.transcribe(
                    audio_path,
                    model=self.cfg.speech.model,
                    language=self.cfg.speech.language,
                    response_format=self.cfg.speech.response_format,
                )
                if not isinstance(response, dict):
                    response = {"text": str(response), "segments": []}
                try:
                    candidate_engine = selected_backend.engine_name()
                except Exception:
                    candidate_engine = None
                selected_engine = candidate_engine.strip() if isinstance(candidate_engine, str) and candidate_engine.strip() else self._engine_name()

                response, discarded = filter_whisper_hallucinations(
                    self.cfg,
                    response=response,
                    audio_path=audio_path,
                    job_payload=payload,
                    stt_engine=selected_engine,
                )
                if discarded:
                    self.state.inc("stt_segments_suppressed", len(discarded))
                    self.state.inc("stt_chunks_suppressed")
                    for item in discarded:
                        add_session_event(
                            self.cfg.storage.database_path,
                            session_id=int(job["session_id"]),
                            stream_id=int(payload["stream_id"]) if payload.get("stream_id") is not None else None,
                            event_type="stt_segment_discarded",
                            detail={
                                "job_id": int(job["id"]),
                                "stt_engine": selected_engine,
                                "source_kind": str(payload.get("source_kind") or ""),
                                "source_node": str(payload.get("source_node") or ""),
                                **item,
                            },
                        )

                # Ne dépense pas de diarisation externe si le garde a supprimé
                # l'intégralité d'une hallucination Whisper.
                if response.get("segments") or str(response.get("text") or "").strip():
                    response = self._diarize_if_needed(audio_path, response)
                ids = insert_transcription(
                    self.cfg.storage.database_path,
                    session_id=int(job["session_id"]),
                    source_kind=str(payload["source_kind"]),
                    source_node=str(payload["source_node"]),
                    capture_started_at=str(payload["capture_started_at"]),
                    payload=response,
                    stt_engine=selected_engine,
                    speaker_namespace=f"chunk_{job['id']}",
                )
                self._deduplicate(int(job["session_id"]), ids, payload)
                reconcile_session_speakers(self.cfg.storage.database_path, int(job["session_id"]))
                if self.cfg.speaker.enabled and ids:
                    try:
                        vp_stats = process_transcription_voiceprints(
                            self.cfg.storage.database_path, audio_path,
                            session_id=int(job["session_id"]), segment_ids=ids, payload=response,
                            source_kind=str(payload["source_kind"]),
                            auto_match_threshold=float(self.cfg.speaker.auto_match_threshold),
                            proposed_match_threshold=float(self.cfg.speaker.proposed_match_threshold),
                            auto_match_margin=float(self.cfg.speaker.auto_match_margin),
                            proposed_match_margin=float(self.cfg.speaker.proposed_match_margin),
                            max_matching_refs_per_device=int(self.cfg.speaker.max_matching_refs_per_device),
                            min_quality=float(self.cfg.speaker.min_quality),
                            backend=str(self.cfg.speaker.backend),
                            neural_model=str(self.cfg.speaker.neural_model),
                            neural_allow_download=bool(self.cfg.speaker.neural_allow_download),
                            neural_auto_match_threshold=float(self.cfg.speaker.neural_auto_match_threshold),
                            neural_proposed_match_threshold=float(self.cfg.speaker.neural_proposed_match_threshold),
                            neural_weight=float(self.cfg.speaker.neural_weight),
                            preview_samples_enabled=bool(self.cfg.speaker.preview_samples_enabled),
                            preview_sample_min_seconds=float(self.cfg.speaker.preview_sample_min_seconds),
                            preview_sample_max_seconds=float(self.cfg.speaker.preview_sample_max_seconds),
                            preview_samples_per_cluster=int(self.cfg.speaker.preview_samples_per_cluster),
                            intra_session_recognition=bool(self.cfg.speaker.intra_session_recognition),
                            intra_session_match_confidence=float(self.cfg.speaker.intra_session_match_confidence),
                            intra_session_split_confidence=float(self.cfg.speaker.intra_session_split_confidence),
                            intra_session_match_margin=float(self.cfg.speaker.intra_session_match_margin),
                        )
                        self.state.set("voiceprints", vp_stats)
                    except Exception as vp_exc:
                        # A voiceprint must never block STT persistence. It is an optional
                        # local identity layer and can be repaired/recomputed later.
                        self.state.set("voiceprints", {"error": str(vp_exc)})
                finish_job(self.cfg.storage.database_path, int(job["id"]))
                self.state.inc("transcriptions")
                self.state.observe_asr(job_id=int(job["id"]), payload=payload, provider_latency_ms=provider_latency_ms)
                output_text = str(response.get("text") or "").strip()
                if not output_text and isinstance(response.get("segments"), list):
                    output_text = " ".join(
                        str(seg.get("text") or "").strip()
                        for seg in response["segments"] if isinstance(seg, dict) and str(seg.get("text") or "").strip()
                    ).strip()
                output_word_count = len(re.findall(r"\w+(?:['’\-]\w+)*", output_text, flags=re.UNICODE))
                add_session_event(
                    self.cfg.storage.database_path,
                    session_id=int(job["session_id"]),
                    stream_id=int(payload["stream_id"]) if payload.get("stream_id") is not None else None,
                    event_type="asr_chunk_transcribed",
                    detail={
                        "job_id": int(job["id"]),
                        "input_duration_ms": int(payload.get("asr_input_duration_ms") or 0),
                        "fresh_duration_ms": int(payload.get("asr_fresh_duration_ms") or 0),
                        "vad_region_count": int(payload.get("asr_vad_region_count") or 0),
                        "leading_overlap_ms": int(payload.get("leading_overlap_ms") or 0),
                        "provider_latency_ms": provider_latency_ms,
                        "stt_route": routing_info.get("route"),
                        "stt_route_reason": routing_info.get("reason"),
                        "stt_engine": selected_engine,
                        "output_word_count": output_word_count,
                        "output_char_count": len(output_text),
                        "inserted_segment_count": len(ids),
                        "suppressed_segment_count": len(discarded),
                        "realtime_factor": round((provider_latency_ms / 1000.0) / (float(payload.get("asr_input_duration_ms") or 0) / 1000.0), 3) if float(payload.get("asr_input_duration_ms") or 0) > 0 else None,
                    },
                )
                self.state.set("provider", selected_backend.snapshot())
                self.state.set("stt_backend", self.provider.snapshot())
                self.state.set("stt_routing", self.router.snapshot())
                log_event(LOG, logging.INFO, "job-completed", job_id=int(job["id"]), session_id=job.get("session_id"),
                          provider_latency_ms=provider_latency_ms, inserted_segments=len(ids))
                if self.cfg.daemon.delete_audio_after_processing:
                    audio_path.unlink(missing_ok=True)
            except ProviderError as exc:
                self.state.error(f"job {job['id']}: {exc}")
                log_event(LOG, logging.ERROR, "provider-error", job_id=int(job["id"]), session_id=job.get("session_id"),
                          kind=exc.kind, status_code=exc.status_code, retry_after_seconds=exc.retry_after_seconds, error=str(exc))
                self.state.set("provider", self.provider.snapshot())
                self.state.set("stt_backend", self.provider.snapshot())
                if exc.kind in {"network", "server", "rate_limit", "quota_exhausted", "circuit_open", "auth", "configuration"}:
                    snap = self.provider.snapshot()
                    delay = exc.retry_after_seconds or snap.get("next_probe_in_seconds") or 15.0
                    defer_job(
                        self.cfg.storage.database_path, int(job["id"]), str(exc),
                        delay_seconds=float(delay), preserve_attempt=True,
                    )
                    if exc.kind == "quota_exhausted":
                        protect_pending_speech_jobs(self.cfg.storage.database_path, reason="quota_exhausted")
                else:
                    state = fail_job(
                        self.cfg.storage.database_path, int(job["id"]), str(exc),
                        max_attempts=self.cfg.daemon.job_max_attempts,
                    )
                    if state == "failed" and self.cfg.daemon.delete_audio_after_processing:
                        audio_path.unlink(missing_ok=True)
            except Exception as exc:
                log_event(LOG, logging.ERROR, "job-error", job_id=int(job["id"]), session_id=job.get("session_id"), error=repr(exc))
                state = fail_job(
                    self.cfg.storage.database_path, int(job["id"]), str(exc),
                    max_attempts=self.cfg.daemon.job_max_attempts,
                )
                self.state.error(f"job {job['id']}: {exc}")
                if state == "failed" and self.cfg.daemon.delete_audio_after_processing:
                    audio_path.unlink(missing_ok=True)
