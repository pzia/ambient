from __future__ import annotations

import json
import shutil
import time
import uuid
from datetime import datetime, timedelta
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .api_version import API_VERSION
from .api_routes import dispatch_modular
from .api_routes.base import ApiResponse, api_error as _error, query_int as _int, query_bool as _bool
from .http_cache import cache_control_for_request, cache_uses_validator, etag_for_bytes, if_none_match_matches
from .api_domain import (
    assign_session_speaker_profile,
    consolidated_utterances,
    event_cursor,
    query_sessions,
    rename_session_api,
    rename_speaker_api,
    session_detail,
    session_speakers,
    speaker_profile_detail,
    speaker_profiles,
    speaker_samples,
    speaker_profile_assignments,
    session_speaker_preview_samples,
    transcript_segments,
    paginated_transcript,
    unassign_session_speaker_profile,
    unassign_profile_from_session,
)
from .config import AppConfig
from .control import read_status, set_paused, capture_state, set_recording_enabled, set_live_transcription_preference
from .refinement import refine_session
from .storage import (
    queue_stats, reconcile_session_speakers, search_segments, get_session,
    get_speaker_audio_sample, create_capture_exclusion_lease, get_capture_exclusion_lease,
    request_release_capture_exclusion, fail_capture_exclusion_lease,
    set_stt_mode, get_stt_mode, get_provider_block, clear_provider_block, global_metrics, ensure_database_ready,
    merge_speaker_profiles, split_speaker_profile, list_speaker_operations, undo_speaker_operation,
    create_session_command, get_session_command, delete_session_business, get_session_audio_archive,
    get_audio_reprocess_job, list_audio_reprocess_jobs, request_audio_reprocess_cancel,
    get_stt_comparison_job, list_stt_comparison_jobs,
    create_continue_session_command, release_session_retention_lease,
    set_capture_source_preferences, capture_source_preferences, speech_backlog_status,
    hallucination_guard_stats, stt_routing_stats,
)
from .webui import resolve_ui_asset
from .attachments import add_attachment_base64, list_attachments, update_attachment, remove_attachment
from .documents import generate_session_document, render_raw_transcript_markdown
from .document_jobs import enqueue_document_generation
from .document_export import externalize_markdown
from .batch import batch_status, enqueue_all_closed_sessions, enqueue_session_batch, compare_batch_to_live
from .speaker_intelligence import suggest_identities
from .voiceprints import duplicate_profile_candidates
from .speaker_backoffice import rematch_session_speakers, list_rematch_suggestions, legacy_prune_candidates, prune_legacy_profiles, accept_rematch_suggestion, reject_rematch_suggestion
from .segment_corrections import split_segment, undo_segment_split, list_segment_split_operations
from .segment_reassignment import reassign_speaker_segments, undo_speaker_segment_reassignment, list_speaker_segment_reassignments
from .reprocessing import request_audio_reprocess
from .provider_quotas import provider_quota_status
from .storage import list_session_documents, get_session_document, list_identity_suggestions, list_batch_transcriptions, get_batch_transcription, delete_pending_batch_transcription, promote_batch_transcription, request_batch_cancel
from .speaker_recognition import recognition_status, benchmark_speaker_model, reindex_speaker_samples, reset_speaker_learning
from .retention import session_audio_status, set_session_audio_retained, retention_global_status, archive_media_path
from .data_migration import storage_status
from .stt_backends import stt_backend_catalog
from .stt_comparison import configured_stt_targets, request_session_stt_comparison
from .stt_selection import set_stt_profile, stt_model_catalog, stt_selection_status
from .diarization import diarization_backend_catalog, normalized_diarization_backend_id
from .streams import targets_snapshot, capture_source_inventory
from .session_structure import (
    SessionStructureError,
    split_session, merge_sessions,
    list_session_structure_operations, get_session_structure_operation,
)


def _project_root() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "VERSION").is_file() and (parent / "contracts" / "openapi.json").is_file():
            return parent
    raise RuntimeError("Contrat OpenAPI introuvable")


def _openapi_spec() -> dict[str, Any]:
    return json.loads((_project_root() / "contracts" / "openapi.json").read_text(encoding="utf-8"))


def _swagger_html() -> str:
    # L'API et le contrat restent totalement locaux. Seul le rendu Swagger UI
    # charge ses assets depuis un CDN ; le fichier contracts/openapi.yaml est
    # fourni pour les outils offline et les projets frontend indépendants.
    return """<!doctype html>
<html><head><meta charset="utf-8"><title>Ambient Transcriber API</title>
<link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css"></head>
<body><div id="swagger-ui"></div>
<script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url:'/api/v1/openapi.json',dom_id:'#swagger-ui',deepLinking:true,displayRequestDuration:true});</script>
</body></html>"""


class ApiApplication:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg

    def route_dependency(self, name: str):
        """Resolve legacy API dependencies through this module.

        Besides preserving long-standing monkey-patch points used by tests and
        embedders, this keeps extracted route modules independent from storage and
        runtime implementation details during the progressive CCR-050 migration.
        """
        return globals()[name]

    def dispatch(self, method: str, target: str, body: Any = None) -> ApiResponse:
        parsed = urlparse(target)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)
        db = self.cfg.storage.database_path
        max_page = max(1, int(self.cfg.api.max_page_size))

        # Contract + human API documentation.
        if method == "GET" and path in {"/openapi.json", "/api/v1/openapi.json"}:
            return ApiResponse(body=_openapi_spec())
        if method == "GET" and path in {"/docs", "/api/v1/docs"}:
            return ApiResponse(body=_swagger_html(), headers={"Content-Type": "text/html; charset=utf-8"})

        modular = dispatch_modular(self, method, path, qs, body, max_page)
        if modular is not None:
            return modular

        # Remaining legacy routes are extracted incrementally by domain.
        if path == "/api/v1/sessions" and method == "GET":
            try:
                limit = _int(qs, "limit", 50, minimum=1, maximum=max_page)
                offset = _int(qs, "offset", 0, minimum=0)
            except ValueError as exc:
                return _error("invalid_query", str(exc))
            return ApiResponse(body=query_sessions(
                db, limit=limit, offset=offset,
                status=qs.get("status", [None])[0], origin=qs.get("origin", [None])[0],
                started_from=qs.get("started_from", [None])[0], started_to=qs.get("started_to", [None])[0],
            ))
        if path == "/api/v1/sessions" and method == "POST":
            if body is None: body = {}
            if not isinstance(body, dict): return _error("invalid_body", "Corps JSON invalide")
            title = str(body.get("title") or "").strip() or None
            replace_active = bool(body.get("replace_active", False))
            status = read_status(self.cfg)
            if not status.get("running"):
                return _error("capture_coordination_unavailable", "Daemon de capture indisponible", status=503)
            command_id = uuid.uuid4().hex
            create_session_command(db, command_id=command_id, title=title, replace_active=replace_active)
            deadline = time.monotonic() + 3.5
            while time.monotonic() < deadline:
                cmd = get_session_command(db, command_id)
                if cmd and cmd.get("state") == "completed":
                    return ApiResponse(status=201, body=cmd.get("result") or {})
                if cmd and cmd.get("state") == "failed":
                    err = str(cmd.get("last_error") or "session_create_failed")
                    if "active_session_conflict" in err:
                        active = read_status(self.cfg).get("current_session_id")
                        return _error("active_session_conflict", "Une session live est déjà active", status=409, details={"active_session_id": active})
                    return _error("session_create_failed", err, status=500)
                time.sleep(0.05)
            return _error("capture_coordination_unavailable", "Le daemon n'a pas accusé réception de la création", status=503)

        if path == "/api/v1/search" and method == "GET":
            query = qs.get("q", [""])[0].strip()
            if not query:
                return _error("missing_query", "Le paramètre q est requis")
            try:
                limit = _int(qs, "limit", 50, minimum=1, maximum=max_page)
                offset = _int(qs, "offset", 0, minimum=0)
            except ValueError as exc:
                return _error("invalid_query", str(exc))
            result = search_segments(db, query, limit=limit, offset=offset, with_page=True)
            result["query"] = query
            return ApiResponse(body=result)
        if path == "/api/v1/speakers" and method == "GET":
            try:
                limit = _int(qs, "limit", 100, minimum=1, maximum=max_page)
                offset = _int(qs, "offset", 0, minimum=0)
            except ValueError as exc:
                return _error("invalid_query", str(exc))
            return ApiResponse(body=speaker_profiles(db, limit=limit, offset=offset, status=qs.get("status", [None])[0]))
        if path == "/api/v1/speaker-duplicate-candidates" and method == "GET":
            try:
                threshold = float(qs.get("threshold", ["0.78"])[0])
                limit = _int(qs, "limit", 100, minimum=1, maximum=max_page)
            except (ValueError, TypeError) as exc:
                return _error("invalid_query", str(exc))
            return ApiResponse(body={"items": duplicate_profile_candidates(db, threshold=threshold, limit=limit)})
        if path == "/api/v1/speaker-recognition/status" and method == "GET":
            return ApiResponse(body=recognition_status(db,backend=self.cfg.speaker.backend,neural_model=self.cfg.speaker.neural_model,allow_download=self.cfg.speaker.neural_allow_download))
        if path == "/api/v1/speaker-recognition/benchmark" and method == "POST":
            payload = body if isinstance(body,dict) else {}
            model = str(payload.get("model") or (f"speakeronnx:{self.cfg.speaker.neural_model}" if self.cfg.speaker.backend in {"neural","hybrid"} else "portable-spectral-pitch-v1"))
            return ApiResponse(body=benchmark_speaker_model(db,model=model,persist=bool(payload.get("persist",True))))
        if path == "/api/v1/speaker-recognition/reindex" and method == "POST":
            payload = body if isinstance(body,dict) else {}
            try:
                limit = max(1,min(5000,int(payload.get("limit",500))))
            except (TypeError,ValueError):
                return _error("invalid_body","limit invalide")
            try:
                result=reindex_speaker_samples(db,model=str(payload.get("model") or self.cfg.speaker.neural_model),allow_download=bool(self.cfg.speaker.neural_allow_download),dry_run=bool(payload.get("dry_run",True)),limit=limit)
            except RuntimeError as exc:
                return _error("speaker_neural_not_ready",str(exc),status=409)
            return ApiResponse(body=result)
        if path == "/api/v1/speaker-recognition/reset" and method == "POST":
            payload = body if isinstance(body, dict) else {}
            scope = str(payload.get("scope") or "acoustic").strip().lower()
            dry_run = bool(payload.get("dry_run", True))
            try:
                return ApiResponse(body=reset_speaker_learning(db, scope=scope, dry_run=dry_run))
            except ValueError as exc:
                code = str(exc) or "invalid_speaker_reset_scope"
                return _error(code, code, status=400)

        if path == "/api/v1/speaker-prune-candidates" and method == "GET":
            raw_ids = qs.get("profile_ids", [""])[0].strip()
            try:
                ids = [int(x) for x in raw_ids.split(",") if x.strip()] if raw_ids else None
            except ValueError:
                return _error("invalid_query", "profile_ids doit être une liste d'entiers séparés par des virgules")
            return ApiResponse(body={"items": legacy_prune_candidates(db, profile_ids=ids)})
        if path == "/api/v1/speaker-prune" and method == "POST":
            if not isinstance(body, dict) or not isinstance(body.get("profile_ids"), list):
                return _error("invalid_body", "profile_ids est requis")
            try:
                ids = [int(x) for x in body["profile_ids"]]
                if not ids: return _error("invalid_body", "profile_ids ne peut pas être vide")
                return ApiResponse(body=prune_legacy_profiles(db, ids, dry_run=bool(body.get("dry_run", True))))
            except (ValueError, TypeError) as exc:
                code=str(exc)
                status=409 if code.startswith("speaker_prune_protected") else 400
                return _error("speaker_prune_invalid", code, status=status)

        if path == "/api/v1/speaker-operations" and method == "GET":
            try:
                profile_id = int(qs["profile_id"][0]) if qs.get("profile_id") else None
                limit = _int(qs, "limit", 100, minimum=1, maximum=max_page)
                offset = _int(qs, "offset", 0, minimum=0)
            except ValueError as exc:
                return _error("invalid_query", str(exc))
            return ApiResponse(body=list_speaker_operations(db, profile_id=profile_id, limit=limit, offset=offset, with_page=True))

        if path == "/api/v1/session-structure-operations" and method == "GET":
            try:
                limit = _int(qs, "limit", 100, minimum=1, maximum=max_page)
                offset = _int(qs, "offset", 0, minimum=0)
            except ValueError as exc:
                return _error("invalid_query", str(exc))
            return ApiResponse(body=list_session_structure_operations(db, limit=limit, offset=offset, with_page=True))

        if path == "/api/v1/sessions/merge" and method == "POST":
            if not isinstance(body, dict) or not isinstance(body.get("session_ids"), list):
                return _error("invalid_session_merge_order", "session_ids est requis")
            try:
                ids = [int(x) for x in body["session_ids"]]
                order = [int(x) for x in body.get("order", ids)]
                result = merge_sessions(
                    db, ids, order=order, dry_run=bool(body.get("dry_run", True)),
                    title=str(body.get("title") or "").strip() or None,
                )
                if not result.get("dry_run") and result.get("new_batch_will_be_enqueued"):
                    try:
                        batch = enqueue_session_batch(self.cfg, int(result["result_session_id"]), force=False)
                        result["new_batch"] = {"id": batch.get("id"), "state": batch.get("state"), "reused": batch.get("reused", False)}
                    except Exception as exc:
                        result.setdefault("warnings", []).append(f"merged_batch_enqueue_failed:{exc}")
                        result["new_batch_will_be_enqueued"] = False
                return ApiResponse(status=200 if result.get("dry_run") else 201, body=result)
            except (ValueError, TypeError):
                return _error("invalid_session_merge_order", "session_ids/order doivent contenir des identifiants entiers")
            except SessionStructureError as exc:
                return _error(exc.code, exc.message, status=exc.status, details=exc.details)

        parts = [p for p in path.split("/") if p]
        # /api/v1/session-structure-operations/{operation_id}
        if len(parts) == 4 and parts[:3] == ["api", "v1", "session-structure-operations"] and method == "GET":
            item = get_session_structure_operation(db, str(parts[3]))
            return ApiResponse(body=item) if item else _error("session_structure_operation_not_found", "Opération structurelle introuvable", status=404)

        # /api/v1/sessions/{id}/...
        if len(parts) >= 4 and parts[:3] == ["api", "v1", "sessions"]:
            try:
                session_id = int(parts[3])
            except ValueError:
                return _error("invalid_session_id", "Identifiant de session invalide")
            if len(parts) == 4:
                if method == "GET":
                    item = session_detail(db, session_id)
                    return ApiResponse(body=item) if item else _error("session_not_found", "Session introuvable", status=404)
                if method == "PATCH":
                    if not isinstance(body, dict) or not str(body.get("title") or "").strip():
                        return _error("invalid_body", "title est requis")
                    try:
                        return ApiResponse(body=rename_session_api(db, session_id, str(body["title"]).strip()))
                    except KeyError:
                        return _error("session_not_found", "Session introuvable", status=404)
                if method == "DELETE":
                    try:
                        result = delete_session_business(db, session_id)
                        return ApiResponse(body=result)
                    except KeyError:
                        return _error("session_not_found", "Session introuvable", status=404)
                    except ValueError as exc:
                        code=str(exc)
                        if code == "active_session_conflict": return _error(code,"Une session active doit être clôturée/remplacée avant suppression",status=409)
                        if code == "session_busy": return _error(code,"La session a un traitement ou une preview en cours",status=409)
                        return _error("session_delete_failed", code, status=500)
            if len(parts) == 5 and parts[4] == "continue" and method == "POST":
                payload = body if isinstance(body, dict) else {}
                replace_active = bool(payload.get("replace_active", False))
                runtime = read_status(self.cfg)
                if not runtime.get("running"):
                    return _error("capture_coordination_unavailable", "Daemon de capture indisponible", status=503)
                try:
                    audio = session_audio_status(self.cfg, session_id)
                except KeyError:
                    return _error("session_not_found", "Session introuvable", status=404)
                session = get_session(db, session_id)
                if not session:
                    return _error("session_not_found", "Session introuvable", status=404)
                if str(session.get("status") or "") != "closed":
                    return _error("session_not_closed", "La session n'est pas fermée", status=409)
                if str(session.get("origin") or "") != "live_capture":
                    return _error("session_origin_not_continuable", "Cette origine de session ne peut pas être continuée", status=409)
                if not bool(audio.get("audio_retained")):
                    return _error("session_audio_unavailable", "Enregistrement d'origine indisponible", status=409)
                active_id = runtime.get("current_session_id")
                if active_id is not None and int(active_id) != session_id and not replace_active:
                    return _error("active_session_conflict", "Une autre session live est active", status=409, details={"active_session_id": active_id})
                command_id = uuid.uuid4().hex
                lease_id = uuid.uuid4().hex
                try:
                    create_continue_session_command(
                        db, command_id=command_id, session_id=session_id,
                        replace_active=replace_active, retention_lease_id=lease_id,
                    )
                except KeyError:
                    return _error("session_not_found", "Session introuvable", status=404)
                except ValueError as exc:
                    code = str(exc)
                    messages = {
                        "session_not_closed": "La session n'est pas fermée",
                        "session_origin_not_continuable": "Cette origine de session ne peut pas être continuée",
                        "session_audio_unavailable": "Enregistrement d'origine indisponible",
                        "session_busy": "La session est occupée par un traitement ou une preview",
                    }
                    return _error(code, messages.get(code, code), status=409)
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    cmd = get_session_command(db, command_id)
                    if cmd and cmd.get("state") == "completed":
                        return ApiResponse(body=cmd.get("result") or {})
                    if cmd and cmd.get("state") == "failed":
                        err = str(cmd.get("last_error") or "session_continue_failed")
                        code = err.strip("'")
                        known = {
                            "session_not_closed", "session_origin_not_continuable", "session_audio_unavailable",
                            "active_session_conflict", "session_busy",
                        }
                        if code in known:
                            return _error(code, code, status=409)
                        return _error("session_continue_failed", err, status=500)
                    time.sleep(0.05)
                # Le lease expire de lui-même; le libérer ici évite de bloquer la rétention.
                release_session_retention_lease(db, lease_id)
                return _error("capture_coordination_unavailable", "Le daemon n'a pas accusé réception de la continuation", status=503)

            if len(parts) == 5 and parts[4] == "stt-comparisons":
                if method == "POST":
                    if not isinstance(body, dict):
                        return _error("invalid_body", "Corps JSON requis")
                    try:
                        return ApiResponse(status=202, body=request_session_stt_comparison(self.cfg, session_id, body))
                    except KeyError as exc:
                        what = str(exc).strip("'")
                        return _error("session_audio_not_found" if what == "session_audio" else f"{what}_not_found", f"{what} introuvable", status=404)
                    except ValueError as exc:
                        code = str(exc)
                        status = 409 if code in {"session_audio_not_available", "comparison_range_empty"} else 400
                        return _error(code, code, status=status)
                if method == "GET":
                    try:
                        limit = _int(qs, "limit", 50, minimum=1, maximum=max_page)
                        offset = _int(qs, "offset", 0, minimum=0)
                        result = list_stt_comparison_jobs(db, session_id, limit=limit, offset=offset, with_page=True)
                        result["session_id"] = session_id
                        return ApiResponse(body=result)
                    except KeyError:
                        return _error("session_not_found", "Session introuvable", status=404)
                    except ValueError as exc:
                        return _error("invalid_query", str(exc))
            if len(parts) == 5 and parts[4] == "audio" and method == "GET":
                try:
                    result=session_audio_status(self.cfg,session_id)
                    for item in result.get("archives",[]):
                        item["preview_endpoint"]=f"/api/v1/sessions/{session_id}/audio/{item['id']}/preview" if item.get("available") else None
                    return ApiResponse(body=result)
                except KeyError:
                    return _error("session_not_found","Session introuvable",status=404)
            if len(parts) == 6 and parts[4:] == ["audio","retain"]:
                try:
                    if method == "POST": return ApiResponse(body=set_session_audio_retained(self.cfg,session_id,True))
                    if method == "DELETE": return ApiResponse(body=set_session_audio_retained(self.cfg,session_id,False))
                except KeyError:
                    return _error("session_not_found","Session introuvable",status=404)
            if len(parts) == 7 and parts[4] == "audio" and parts[6] == "preview" and method == "POST":
                try: archive_id=int(parts[5])
                except ValueError: return _error("invalid_audio_archive_id","Identifiant archive audio invalide")
                archive=get_session_audio_archive(db,archive_id)
                if not archive or int(archive.get("session_id") or -1)!=session_id:
                    return _error("session_audio_not_found","Audio retenu introuvable",status=404)
                try:
                    archive_media_path(self.cfg,archive_id)
                except (KeyError,FileNotFoundError):
                    return _error("session_audio_not_available","Fichier audio retenu indisponible",status=409)
                lease_id=uuid.uuid4().hex
                expires=(datetime.now().astimezone()+timedelta(seconds=max(5,int(self.cfg.speaker.preview_lease_seconds)))).isoformat(timespec="milliseconds")
                try:
                    create_capture_exclusion_lease(db,lease_id=lease_id,session_id=session_id,sample_id=None,
                        pre_margin_ms=max(0,int(self.cfg.speaker.preview_pre_margin_ms)),post_margin_ms=max(0,int(self.cfg.speaker.preview_post_margin_ms)),expires_at=expires,
                        reason="session-audio-preview",audio_archive_id=archive_id)
                except RuntimeError as exc:
                    if str(exc)=="preview_conflict": return _error("preview_conflict","Une preview audio est déjà active",status=409)
                    raise
                deadline=time.monotonic()+max(0.2,float(self.cfg.speaker.preview_activation_timeout_seconds)); active=None
                while time.monotonic()<deadline:
                    active=get_capture_exclusion_lease(db,lease_id)
                    if active and active.get("state")=="active": break
                    time.sleep(0.05)
                if not active or active.get("state")!="active":
                    fail_capture_exclusion_lease(db,lease_id,"capture daemon did not acknowledge exclusion")
                    return _error("capture_coordination_unavailable","Le daemon de capture n'a pas confirmé l'exclusion",status=503)
                time.sleep(max(0,int(self.cfg.speaker.preview_pre_margin_ms))/1000.0)
                return ApiResponse(status=201,body={
                    "preview_id": lease_id,
                    "audio_url": f"/api/v1/audio-previews/{lease_id}/media",
                    "expires_at": expires,
                    "pre_margin_ms": max(0, int(self.cfg.speaker.preview_pre_margin_ms)),
                    "post_margin_ms": max(0, int(self.cfg.speaker.preview_post_margin_ms)),
                    "archive_id": archive_id,
                })
            if len(parts) == 6 and parts[4:] == ["audio","reprocess"] and method == "POST":
                if not isinstance(body,dict): return _error("invalid_body","Corps JSON requis")
                try:
                    result=request_audio_reprocess(self.cfg,session_id,body)
                    return ApiResponse(status=200 if result.get("dry_run") else 202,body=result)
                except KeyError as exc:
                    what=str(exc).strip("'")
                    code="session_audio_not_found" if what=="session_audio" else f"{what}_not_found"
                    return _error(code,f"{what} introuvable",status=404)
                except ValueError as exc:
                    code=str(exc); status=409 if code in {"session_audio_not_available","diarization_reprocess_unavailable","reprocess_range_empty"} else 400
                    return _error(code,code,status=status)
            if len(parts) == 6 and parts[4:] == ["audio","reprocess-jobs"] and method == "GET":
                try:
                    limit=_int(qs,"limit",50,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                except ValueError as exc: return _error("invalid_query",str(exc))
                try:
                    result=list_audio_reprocess_jobs(db,session_id,limit=limit,offset=offset,with_page=True); result["session_id"]=session_id
                    return ApiResponse(body=result)
                except KeyError: return _error("session_not_found","Session introuvable",status=404)
            if len(parts) == 5 and parts[4] == "speaker-segment-reassignments":
                if method == "GET":
                    try:
                        limit=_int(qs,"limit",100,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                        result=list_speaker_segment_reassignments(db,session_id,limit=limit,offset=offset,with_page=True); result["session_id"]=session_id
                        return ApiResponse(body=result)
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                    except ValueError as exc: return _error("invalid_query",str(exc))
                if method == "POST":
                    if not isinstance(body,dict) or not isinstance(body.get("segment_ids"),list): return _error("invalid_body","segment_ids est requis")
                    try:
                        target_profile=body.get("target_profile_id"); target_profile=int(target_profile) if target_profile is not None else None
                        result=reassign_speaker_segments(db,session_id,segment_ids=body["segment_ids"],target_speaker_cluster=body.get("target_speaker_cluster"),target_profile_id=target_profile)
                        return ApiResponse(status=201,body=result)
                    except KeyError as exc:
                        what=str(exc).strip("'"); mapping={"segment":"segment_not_found","speaker_cluster":"speaker_cluster_not_found","speaker_profile":"speaker_profile_not_found","session":"session_not_found"}; return _error(mapping.get(what,f"{what}_not_found"),f"{what} introuvable",status=404)
                    except (ValueError,TypeError) as exc:
                        code=str(exc); status=409 if code in {"segment_superseded","speaker_reassignment_conflict"} else 400; return _error(code,code,status=status)
            if len(parts) == 5 and parts[4] == "speaker-rematch":
                if method == "POST":
                    payload = body if isinstance(body, dict) else {}
                    try:
                        return ApiResponse(body=rematch_session_speakers(
                            db, session_id,
                            threshold=float(payload.get("threshold", 0.90)),
                            min_margin=float(payload.get("min_margin", 0.015)),
                            dry_run=bool(payload.get("dry_run", False)),
                        ))
                    except KeyError:
                        return _error("session_not_found", "Session introuvable", status=404)
                    except (ValueError, TypeError) as exc:
                        return _error("speaker_rematch_invalid", str(exc), status=400)
            if len(parts) == 5 and parts[4] == "speaker-rematch-suggestions" and method == "GET":
                try:
                    current_only = qs.get("current_only", ["true"])[0].lower() not in {"0","false","no"}
                    return ApiResponse(body={"session_id":session_id,"items":list_rematch_suggestions(db,session_id,current_only=current_only)})
                except KeyError:
                    return _error("session_not_found", "Session introuvable", status=404)
            if len(parts) == 7 and parts[4] == "speaker-rematch-suggestions" and parts[6] in {"accept","reject"} and method == "POST":
                try: suggestion_id=int(parts[5])
                except ValueError: return _error("invalid_speaker_rematch_suggestion_id","Identifiant suggestion invalide")
                try:
                    result = accept_rematch_suggestion(db,session_id,suggestion_id) if parts[6]=="accept" else reject_rematch_suggestion(db,session_id,suggestion_id)
                    return ApiResponse(body=result)
                except KeyError:
                    return _error("speaker_rematch_suggestion_not_found","Suggestion introuvable",status=404)
                except ValueError as exc:
                    return _error("speaker_rematch_suggestion_conflict",str(exc),status=409)

            if len(parts) == 5 and parts[4] == "segment-splits" and method == "GET":
                paginated = "limit" in qs or "offset" in qs
                try:
                    if paginated:
                        limit=_int(qs,"limit",100,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                        result=list_segment_split_operations(db,session_id,limit=limit,offset=offset,with_page=True); result["session_id"]=session_id
                        return ApiResponse(body=result)
                    items=list_segment_split_operations(db,session_id)
                    return ApiResponse(body={"session_id":session_id,"items":items})
                except KeyError: return _error("session_not_found","Session introuvable",status=404)
                except ValueError as exc: return _error("invalid_query",str(exc))

            if len(parts) == 5 and parts[4] == "attachments":
                if method == "GET":
                    try:
                        if "limit" in qs or "offset" in qs:
                            limit=_int(qs,"limit",100,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                            result=list_attachments(self.cfg,session_id,limit=limit,offset=offset,with_page=True); result["session_id"]=session_id
                            return ApiResponse(body=result)
                        return ApiResponse(body={"session_id":session_id,"items":list_attachments(self.cfg,session_id)})
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                    except ValueError as exc: return _error("invalid_query",str(exc))
                if method == "POST":
                    if not isinstance(body,dict): return _error("invalid_body","Corps JSON requis")
                    try: return ApiResponse(status=201,body=add_attachment_base64(self.cfg,session_id,body))
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                    except ValueError as exc:
                        code=str(exc); return _error(code,code,status=413 if code=="attachment_too_large" else 400)
            if len(parts) == 5 and parts[4] == "speaker-identity-suggestions":
                if method == "GET":
                    try: return ApiResponse(body={"session_id":session_id,"items":list_identity_suggestions(db,session_id)})
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                if method == "POST":
                    custom=str(body.get("prompt") or "").strip() if isinstance(body,dict) else None
                    try: return ApiResponse(status=202,body=suggest_identities(self.cfg,session_id,custom_prompt=custom or None))
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                    except ValueError as exc: return _error(str(exc),str(exc),status=409)
                    except Exception as exc: return _error("speaker_identity_generation_failed",str(exc),status=502)
            if len(parts) == 5 and parts[4] == "batch-transcriptions":
                if method == "GET":
                    try:
                        include_content=_bool(qs,"include_content",True)
                        if "limit" in qs or "offset" in qs:
                            limit=_int(qs,"limit",100,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                            result=list_batch_transcriptions(db,session_id=session_id,limit=limit,offset=offset,with_page=True,include_markdown=include_content); result["session_id"]=session_id
                            return ApiResponse(body=result)
                        if not get_session(db, session_id):
                            return _error("session_not_found", "Session introuvable", status=404)
                        return ApiResponse(body={"session_id":session_id,"items":list_batch_transcriptions(db,session_id=session_id,include_markdown=include_content)})
                    except ValueError as exc: return _error("invalid_query",str(exc))
                if method == "POST":
                    force = bool(body.get("force", False)) if isinstance(body, dict) else False
                    try:
                        return ApiResponse(status=202, body=enqueue_session_batch(self.cfg, session_id, force=force))
                    except KeyError:
                        return _error("session_not_found", "Session introuvable", status=404)
                    except ValueError as exc:
                        code=str(exc); return _error(code, code, status=409 if code=="session_not_closed" else 400)
            if len(parts) == 5 and parts[4] == "documents":
                if method == "GET":
                    try:
                        paginated="limit" in qs or "offset" in qs
                        if paginated:
                            limit=_int(qs,"limit",100,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                            result=list_session_documents(db,session_id,limit=limit,offset=offset,with_page=True); items=result["items"]
                        else:
                            result=None; items=list_session_documents(db,session_id)
                        for item in items:
                            if item.get("filename"):
                                item["download_url"]=f"/api/v1/session-documents/{item['id']}/download"
                        if result is not None:
                            result["session_id"]=session_id; return ApiResponse(body=result)
                        return ApiResponse(body={"session_id":session_id,"items":items})
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                    except ValueError as exc: return _error("invalid_query",str(exc))
                if method == "POST":
                    if not isinstance(body,dict): return _error("invalid_body","Corps JSON requis")
                    mode=str(body.get("mode") or "").strip(); prompt=str(body.get("prompt") or "").strip() or None; force=bool(body.get("force",False))
                    try:
                        job=enqueue_document_generation(self.cfg,session_id,mode=mode,custom_prompt=prompt,force=force)
                        return ApiResponse(status=202,body=job)
                    except KeyError: return _error("session_not_found","Session introuvable",status=404)
                    except ValueError as exc: return _error(str(exc),str(exc),status=409 if str(exc) in {"empty_transcript"} else 400)
            if len(parts) == 5 and parts[4] == "split" and method == "POST":
                if not isinstance(body, dict) or body.get("before_segment_id") is None:
                    return _error("invalid_session_split_point", "before_segment_id est requis")
                try:
                    result = split_session(
                        db, session_id, before_segment_id=int(body["before_segment_id"]),
                        dry_run=bool(body.get("dry_run", True)),
                        left_title=str(body.get("left_title") or "").strip() or None,
                        right_title=str(body.get("right_title") or "").strip() or None,
                    )
                    return ApiResponse(status=200 if result.get("dry_run") else 201, body=result)
                except (ValueError, TypeError):
                    return _error("invalid_session_split_point", "before_segment_id doit être un entier")
                except SessionStructureError as exc:
                    return _error(exc.code, exc.message, status=exc.status, details=exc.details)

            if len(parts) == 5 and parts[4] == "transcript.md" and method == "GET":
                try:
                    timestamps = _bool(qs, "timestamps", True)
                    markdown = render_raw_transcript_markdown(self.cfg, session_id, timestamps=timestamps)
                except KeyError:
                    return _error("session_not_found", "Session introuvable", status=404)
                except ValueError as exc:
                    code = str(exc)
                    return _error(code, code, status=409 if code == "empty_transcript" else 400)
                try:
                    externalize_markdown(self.cfg, session_id, document_type="raw_transcript", markdown=markdown)
                except (OSError, ValueError):
                    # Le téléchargement brut ne doit jamais dépendre du dépôt externe.
                    pass
                filename = f"session-{session_id}-transcript.md"
                return ApiResponse(
                    body=markdown,
                    headers={
                        "Content-Type": "text/markdown; charset=utf-8",
                        "Content-Disposition": f'attachment; filename="{filename}"',
                    },
                )
            if len(parts) == 5 and parts[4] == "transcript" and method == "GET":
                view = qs.get("view", ["utterances"])[0]
                try:
                    include_duplicates = _bool(qs, "include_duplicates", False)
                    max_gap_ms = _int(qs, "max_gap_ms", 1600, minimum=0, maximum=10000)
                    paginated = "limit" in qs or "cursor" in qs
                    limit = _int(qs, "limit", 200, minimum=1, maximum=500) if paginated else None
                    cursor = qs.get("cursor", [None])[0] if paginated else None
                except ValueError as exc:
                    return _error("invalid_query", str(exc))
                if view not in {"segments", "utterances"}:
                    return _error("invalid_view", "view doit valoir utterances ou segments")
                if paginated:
                    try:
                        result = paginated_transcript(
                            db, session_id, view=view, limit=int(limit or 200), cursor=cursor,
                            include_duplicates=include_duplicates, max_gap_ms=max_gap_ms,
                        )
                    except ValueError as exc:
                        code = str(exc)
                        if code == "invalid_transcript_cursor":
                            return _error(code, "Curseur transcript invalide ou incompatible")
                        return _error("invalid_query", code)
                    if result is None:
                        return _error("session_not_found", "Session introuvable", status=404)
                    return ApiResponse(body=result)
                if view == "segments":
                    items = transcript_segments(db, session_id, include_duplicates=include_duplicates)
                else:
                    items = consolidated_utterances(db, session_id, max_gap_ms=max_gap_ms)
                if items is None:
                    return _error("session_not_found", "Session introuvable", status=404)
                return ApiResponse(body={"session_id": session_id, "view": view, "items": items})
            if len(parts) == 5 and parts[4] == "speakers" and method == "GET":
                items = session_speakers(db, session_id)
                return ApiResponse(body={"session_id": session_id, "items": items}) if items is not None else _error("session_not_found", "Session introuvable", status=404)
            if len(parts) == 6 and parts[4:] == ["speakers", "reconcile"] and method == "POST":
                if session_detail(db, session_id) is None:
                    return _error("session_not_found", "Session introuvable", status=404)
                return ApiResponse(body=reconcile_session_speakers(db, session_id))
            if len(parts) == 5 and parts[4] == "refine" and method == "POST":
                if session_detail(db, session_id) is None:
                    return _error("session_not_found", "Session introuvable", status=404)
                force = bool(body.get("force", False)) if isinstance(body, dict) else False
                return ApiResponse(status=202, body=refine_session(self.cfg, session_id, force=force))
            if len(parts) == 7 and parts[4] == "speakers" and parts[6] == "samples" and method == "GET":
                speaker_cluster = str(parts[5]).strip()
                if not speaker_cluster:
                    return _error("invalid_speaker_cluster", "speaker_cluster invalide")
                try:
                    items = session_speaker_preview_samples(db, session_id, speaker_cluster)
                except KeyError as exc:
                    what = str(exc).strip("'")
                    if what == "speaker_cluster":
                        return _error("speaker_cluster_not_found", "Speaker de session introuvable", status=404)
                    return _error("session_not_found", "Session introuvable", status=404)
                return ApiResponse(body={"session_id": session_id, "speaker_cluster": speaker_cluster, "items": items})
            if len(parts) == 7 and parts[4] == "speaker-samples" and parts[6] == "preview" and method == "POST":
                try:
                    sample_id = int(parts[5])
                except ValueError:
                    return _error("invalid_sample_id", "Identifiant sample invalide")
                if session_detail(db, session_id) is None:
                    return _error("session_not_found", "Session introuvable", status=404)
                sample = get_speaker_audio_sample(db, sample_id)
                if not sample or int(sample.get("session_id") or -1) != session_id:
                    return _error("speaker_sample_not_found", "Sample audio introuvable", status=404)
                audio_path = Path(str(sample.get("audio_path") or ""))
                if not audio_path.is_file():
                    return _error("sample_not_previewable", "Audio du sample indisponible", status=409)
                lease_id = uuid.uuid4().hex
                expires = (datetime.now().astimezone() + timedelta(seconds=max(5, int(self.cfg.speaker.preview_lease_seconds)))).isoformat(timespec="milliseconds")
                try:
                    create_capture_exclusion_lease(
                        db, lease_id=lease_id, session_id=session_id, sample_id=sample_id,
                        pre_margin_ms=max(0, int(self.cfg.speaker.preview_pre_margin_ms)),
                        post_margin_ms=max(0, int(self.cfg.speaker.preview_post_margin_ms)), expires_at=expires,
                    )
                except RuntimeError as exc:
                    if str(exc) == "preview_conflict":
                        return _error("preview_conflict", "Une preview audio est déjà active", status=409)
                    raise
                deadline = time.monotonic() + max(0.2, float(self.cfg.speaker.preview_activation_timeout_seconds))
                active = None
                while time.monotonic() < deadline:
                    active = get_capture_exclusion_lease(db, lease_id)
                    if active and active.get("state") == "active":
                        break
                    time.sleep(0.05)
                if not active or active.get("state") != "active":
                    fail_capture_exclusion_lease(db, lease_id, "capture daemon did not acknowledge exclusion")
                    return _error("capture_coordination_unavailable", "Le daemon de capture n'a pas confirmé l'exclusion", status=503)
                # La gate est déjà active côté daemon ; cette marge absorbe la latence
                # des périphériques avant que le navigateur puisse recevoir le média.
                time.sleep(max(0, int(self.cfg.speaker.preview_pre_margin_ms)) / 1000.0)
                return ApiResponse(status=201, body={
                    "preview_id": lease_id,
                    "audio_url": f"/api/v1/audio-previews/{lease_id}/media",
                    "expires_at": expires,
                    "pre_margin_ms": max(0, int(self.cfg.speaker.preview_pre_margin_ms)),
                    "post_margin_ms": max(0, int(self.cfg.speaker.preview_post_margin_ms)),
                })
            if len(parts) == 5 and parts[4] == "speaker-matches" and method == "POST":
                if not isinstance(body, dict) or not str(body.get("speaker_cluster") or "").strip():
                    return _error("invalid_body", "speaker_cluster est requis")
                profile_id = body.get("profile_id")
                try:
                    profile_id = int(profile_id) if profile_id is not None else None
                except (ValueError, TypeError):
                    return _error("invalid_body", "profile_id doit être un entier ou null")
                try:
                    result = assign_session_speaker_profile(
                        db, session_id, str(body["speaker_cluster"]).strip(), profile_id=profile_id,
                        display_name=str(body.get("display_name") or "").strip() or None,
                    )
                except KeyError as exc:
                    what = str(exc).strip("'")
                    return _error(f"{what}_not_found", f"{what} introuvable", status=404)
                return ApiResponse(body=result)
            if len(parts) == 6 and parts[4] == "speaker-profile-assignments" and method == "DELETE":
                try:
                    profile_id = int(parts[5])
                except ValueError:
                    return _error("invalid_profile_id", "Identifiant profil invalide")
                try:
                    result = unassign_profile_from_session(db, session_id, profile_id)
                except ValueError as exc:
                    code = str(exc)
                    return _error(code, "Identifiant invalide")
                except KeyError as exc:
                    what = str(exc).strip("'")
                    code = "speaker_profile_not_found" if what == "speaker_profile" else f"{what}_not_found"
                    return _error(code, "Profil speaker introuvable" if what == "speaker_profile" else f"{what} introuvable", status=404)
                except RuntimeError as exc:
                    if str(exc) == "session_speaker_assignment_conflict":
                        return _error("session_speaker_assignment_conflict", "Une correction concurrente a rendu l'opération ambiguë", status=409)
                    raise
                return ApiResponse(body=result)

            if len(parts) == 6 and parts[4] == "speaker-matches" and method == "DELETE":
                speaker_cluster = str(parts[5]).strip()
                if not speaker_cluster:
                    return _error("invalid_speaker_cluster", "speaker_cluster invalide")
                try:
                    result = unassign_session_speaker_profile(db, session_id, speaker_cluster)
                except KeyError as exc:
                    what = str(exc).strip("'")
                    if what == "speaker_cluster":
                        return _error("speaker_cluster_not_found", "Speaker de session introuvable", status=404)
                    return _error(f"{what}_not_found", f"{what} introuvable", status=404)
                return ApiResponse(body=result)

        # /api/v1/segments/{segment_id}/split
        if len(parts) == 5 and parts[:3] == ["api","v1","segments"] and parts[4] == "split" and method == "POST":
            try: segment_id=int(parts[3])
            except ValueError: return _error("invalid_segment_id","Identifiant segment invalide")
            if not isinstance(body,dict) or not isinstance(body.get("parts"),list): return _error("invalid_body","parts est requis")
            try:
                return ApiResponse(status=201,body=split_segment(db,segment_id,body["parts"]))
            except KeyError as exc:
                what=str(exc).strip("'")
                return _error(f"{what}_not_found",f"{what} introuvable",status=404)
            except ValueError as exc:
                return _error("segment_split_invalid",str(exc),status=409 if "superseded" in str(exc) else 400)

        # /api/v1/segment-split-operations/{operation_id}/undo
        if len(parts) == 5 and parts[:3] == ["api","v1","segment-split-operations"] and parts[4] == "undo" and method == "POST":
            try: return ApiResponse(body=undo_segment_split(db,str(parts[3])))
            except KeyError: return _error("segment_split_operation_not_found","Opération de split introuvable",status=404)
            except ValueError as exc: return _error("segment_split_conflict",str(exc),status=409)

        # /api/v1/stt-comparison-jobs/{job_id}
        if len(parts) == 4 and parts[:3] == ["api","v1","stt-comparison-jobs"] and method == "GET":
            item = get_stt_comparison_job(db, str(parts[3]))
            return ApiResponse(body=item) if item else _error("stt_comparison_job_not_found", "Job de comparaison STT introuvable", status=404)

        # /api/v1/audio-reprocess-jobs/{job_id}/cancel
        if len(parts) == 5 and parts[:3] == ["api","v1","audio-reprocess-jobs"] and parts[4] == "cancel" and method == "POST":
            job_id = str(parts[3]).strip()
            if not job_id:
                return _error("invalid_job_id", "Identifiant job invalide")
            try:
                result = request_audio_reprocess_cancel(db, job_id)
            except KeyError:
                return _error("audio_reprocess_job_not_found", "Job de retraitement introuvable", status=404)
            except ValueError as exc:
                raw = str(exc)
                if raw.startswith("audio_reprocess_job_not_cancellable|"):
                    state = raw.split("|", 1)[1]
                    return _error("audio_reprocess_job_not_cancellable", "Le job est déjà terminal", status=409, details={"state": state})
                return _error("audio_reprocess_job_cancel_conflict", raw, status=409)
            return ApiResponse(status=200 if result.get("state") == "cancelled" else 202, body=result)

        # /api/v1/audio-reprocess-jobs/{job_id}
        if len(parts) == 4 and parts[:3] == ["api","v1","audio-reprocess-jobs"] and method == "GET":
            item=get_audio_reprocess_job(db,str(parts[3])); return ApiResponse(body=item) if item else _error("audio_reprocess_job_not_found","Job de retraitement introuvable",status=404)

        # /api/v1/speaker-segment-reassignment-operations/{operation_id}/undo
        if len(parts) == 5 and parts[:3] == ["api","v1","speaker-segment-reassignment-operations"] and parts[4] == "undo" and method == "POST":
            try: return ApiResponse(body=undo_speaker_segment_reassignment(db,str(parts[3])))
            except KeyError: return _error("speaker_reassignment_operation_not_found","Opération introuvable",status=404)
            except ValueError as exc: return _error("speaker_reassignment_conflict",str(exc),status=409)

        # /api/v1/batch-transcriptions/{batch_id}/cancel
        if len(parts) == 5 and parts[:3] == ["api","v1","batch-transcriptions"] and parts[4] == "cancel" and method == "POST":
            try:
                result = request_batch_cancel(db, str(parts[3]))
                return ApiResponse(status=200 if result.get("state") == "cancelled" else 202, body=result)
            except KeyError:
                return _error("batch_transcription_not_found", "Transcription batch introuvable", status=404)
            except ValueError as exc:
                raw = str(exc)
                state = raw.split("|", 1)[1] if "|" in raw else None
                return _error("batch_not_cancellable", "Le batch est déjà terminal", status=409, details={"state": state})

        # /api/v1/batch-transcriptions/{batch_id}/comparison
        if len(parts) == 5 and parts[:3] == ["api","v1","batch-transcriptions"] and parts[4] == "comparison" and method == "GET":
            try:
                return ApiResponse(body=compare_batch_to_live(db, str(parts[3])))
            except KeyError:
                return _error("batch_transcription_not_found", "Transcription batch introuvable", status=404)

        # /api/v1/batch-transcriptions/{batch_id}/promote
        if len(parts) == 5 and parts[:3] == ["api","v1","batch-transcriptions"] and parts[4] == "promote" and method == "POST":
            payload = body if isinstance(body, dict) else {}
            try:
                return ApiResponse(body=promote_batch_transcription(db, str(parts[3]), dry_run=bool(payload.get("dry_run", False))))
            except KeyError:
                return _error("batch_transcription_not_found", "Transcription batch introuvable", status=404)
            except ValueError as exc:
                code = str(exc)
                return _error("batch_promotion_conflict", code, status=409)

        # /api/v1/batch-transcriptions/{batch_id}
        if len(parts) == 4 and parts[:3] == ["api","v1","batch-transcriptions"]:
            if method == "GET":
                include_segments = _bool(qs, "include_segments", False)
                item = get_batch_transcription(db, str(parts[3]), include_segments=include_segments)
                return ApiResponse(body=item) if item else _error("batch_transcription_not_found", "Transcription batch introuvable", status=404)
            if method == "DELETE":
                try:
                    return ApiResponse(body=delete_pending_batch_transcription(db, str(parts[3])))
                except KeyError:
                    return _error("batch_transcription_not_found", "Transcription batch introuvable", status=404)
                except ValueError as exc:
                    raw = str(exc)
                    state = raw.split("|",1)[1] if "|" in raw else None
                    return _error("batch_not_deletable", "Seul un batch en attente peut être supprimé", status=409, details={"state": state})

        # /api/v1/session-attachments/{attachment_id}
        if len(parts) == 4 and parts[:3] == ["api","v1","session-attachments"]:
            try: attachment_id=int(parts[3])
            except ValueError: return _error("invalid_attachment_id","Identifiant PJ invalide")
            if method == "PATCH":
                if not isinstance(body,dict) or "enabled_for_llm" not in body: return _error("invalid_body","enabled_for_llm est requis")
                try: return ApiResponse(body=update_attachment(self.cfg,attachment_id,enabled_for_llm=bool(body["enabled_for_llm"])))
                except KeyError: return _error("attachment_not_found","Pièce jointe introuvable",status=404)
            if method == "DELETE":
                try: return ApiResponse(body=remove_attachment(self.cfg,attachment_id))
                except KeyError: return _error("attachment_not_found","Pièce jointe introuvable",status=404)

        # /api/v1/session-documents/{document_id}/download
        if len(parts) == 5 and parts[:3] == ["api","v1","session-documents"] and parts[4] == "download" and method == "GET":
            try: document_id=int(parts[3])
            except ValueError: return _error("invalid_document_id","Identifiant document invalide")
            item=get_session_document(db,document_id)
            if not item: return _error("session_document_not_found","Document introuvable",status=404)
            filename=str(item.get("filename") or f"session-{item.get('session_id')}-document-{document_id}.md").replace('"','')
            return ApiResponse(body=str(item.get("markdown") or ""), headers={"Content-Type":"text/markdown; charset=utf-8","Content-Disposition":f'attachment; filename="{filename}"'})

        # /api/v1/session-documents/{document_id}
        if len(parts) == 4 and parts[:3] == ["api","v1","session-documents"] and method == "GET":
            try: document_id=int(parts[3])
            except ValueError: return _error("invalid_document_id","Identifiant document invalide")
            item=get_session_document(db,document_id)
            return ApiResponse(body=item) if item else _error("session_document_not_found","Document introuvable",status=404)

        # /api/v1/audio-previews/{preview_id}
        if len(parts) == 4 and parts[:3] == ["api", "v1", "audio-previews"] and method == "DELETE":
            lease_id = str(parts[3]).strip()
            lease = request_release_capture_exclusion(db, lease_id)
            if not lease:
                return _error("preview_not_found", "Preview introuvable", status=404)
            return ApiResponse(body={"preview_id": lease_id, "state": lease.get("state"), "idempotent": True})

        # /api/v1/speaker-operations/{operation_id}/undo
        if len(parts) == 5 and parts[:3] == ["api", "v1", "speaker-operations"] and parts[4] == "undo" and method == "POST":
            try:
                return ApiResponse(body=undo_speaker_operation(db, str(parts[3])))
            except KeyError:
                return _error("speaker_operation_not_found", "Opération speaker introuvable", status=404)
            except ValueError as exc:
                code = str(exc)
                if code == "operation_conflict":
                    return _error("speaker_operation_conflict", "L'opération ne peut plus être annulée car les données ont changé", status=409)
                return _error("speaker_operation_invalid", code, status=409)

        # /api/v1/speakers/{id}/...
        if len(parts) >= 4 and parts[:3] == ["api", "v1", "speakers"]:
            try:
                profile_id = int(parts[3])
            except ValueError:
                return _error("invalid_speaker_id", "Identifiant speaker invalide")
            if len(parts) == 4:
                if method == "GET":
                    item = speaker_profile_detail(db, profile_id)
                    return ApiResponse(body=item) if item else _error("speaker_not_found", "Profil speaker introuvable", status=404)
                if method == "PATCH":
                    if not isinstance(body, dict) or not str(body.get("display_name") or "").strip():
                        return _error("invalid_body", "display_name est requis")
                    try:
                        return ApiResponse(body=rename_speaker_api(db, profile_id, str(body["display_name"]).strip()))
                    except KeyError:
                        return _error("speaker_not_found", "Profil speaker introuvable", status=404)
            if len(parts) == 5 and parts[4] == "merge" and method == "POST":
                if not isinstance(body, dict) or body.get("target_profile_id") is None:
                    return _error("invalid_body", "target_profile_id est requis")
                try:
                    target_profile_id = int(body["target_profile_id"])
                    return ApiResponse(body=merge_speaker_profiles(db, profile_id, target_profile_id))
                except KeyError as exc:
                    what = str(exc).strip("'")
                    return _error(f"{what}_not_found", "Profil speaker introuvable", status=404)
                except (ValueError, TypeError) as exc:
                    code = str(exc)
                    status = 409 if code in {"same_profile", "source_already_merged"} else 400
                    return _error(f"speaker_merge_{code}", code, status=status)
            if len(parts) == 5 and parts[4] == "split" and method == "POST":
                if not isinstance(body, dict) or body.get("session_id") is None or not str(body.get("speaker_cluster") or "").strip():
                    return _error("invalid_body", "session_id et speaker_cluster sont requis")
                try:
                    return ApiResponse(body=split_speaker_profile(db, profile_id, int(body["session_id"]), str(body["speaker_cluster"]).strip(), display_name=str(body.get("display_name") or "").strip() or None))
                except KeyError as exc:
                    what = str(exc).strip("'")
                    return _error(f"{what}_not_found", f"{what} introuvable", status=404)
                except (ValueError, TypeError) as exc:
                    return _error("speaker_split_invalid", str(exc), status=400)
            if len(parts) == 5 and parts[4] == "assignments" and method == "GET":
                try:
                    limit=_int(qs,"limit",100,minimum=1,maximum=max_page); offset=_int(qs,"offset",0,minimum=0)
                except ValueError as exc: return _error("invalid_query",str(exc))
                result=speaker_profile_assignments(db,profile_id,limit=limit,offset=offset)
                return ApiResponse(body=result) if result is not None else _error("speaker_not_found","Profil speaker introuvable",status=404)
            if len(parts) == 5 and parts[4] == "samples" and method == "GET":
                try:
                    limit = _int(qs, "limit", 20, minimum=1, maximum=max_page)
                    offset = _int(qs, "offset", 0, minimum=0)
                except ValueError as exc:
                    return _error("invalid_query", str(exc))
                result = speaker_samples(db, profile_id, limit=limit, offset=offset, with_page=True)
                return ApiResponse(body=result) if result is not None else _error("speaker_not_found", "Profil speaker introuvable", status=404)

        # Compatibility aliases from API pre-v1.5. They are intentionally absent
        # from the published v1 contract.
        if path == "/health" and method == "GET":
            return self.dispatch("GET", "/api/v1/health")
        if path == "/status" and method == "GET":
            return self.dispatch("GET", "/api/v1/status")
        if path == "/sessions" and method == "GET":
            return ApiResponse(body=query_sessions(db, limit=min(200, max(1, int(qs.get("limit", ["50"])[0]))))["items"])
        if path.startswith("/sessions/") and method == "GET":
            try:
                sid = int(path.rsplit("/", 1)[1])
            except ValueError:
                return _error("invalid_session_id", "Identifiant invalide")
            payload = get_session(db, sid)
            return ApiResponse(body=payload) if payload else _error("session_not_found", "Session introuvable", status=404)
        if path == "/search" and method == "GET":
            query = qs.get("q", [""])[0].strip()
            return ApiResponse(body=search_segments(db, query)) if query else _error("missing_query", "q requis")
        if path == "/pause" and method == "POST":
            return ApiResponse(body=set_paused(self.cfg, True))
        if path == "/resume" and method == "POST":
            return ApiResponse(body=set_paused(self.cfg, False))

        return _error("not_found", "Route introuvable", status=404)


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve_api(cfg: AppConfig) -> int:
    # Migration happens before accepting HTTP requests, never in the first UI GET.
    ensure_database_ready(cfg.storage.database_path)
    app = ApiApplication(cfg)

    class Handler(BaseHTTPRequestHandler):
        server_version = f"AmbientTranscriber/{__version__}"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            # Systemd already captures process output; keep request logs quiet by default.
            return

        def _origin(self) -> str | None:
            return self.headers.get("Origin")

        def _cors_headers(self) -> dict[str, str]:
            origin = self._origin()
            if origin and origin in self.server.cfg.api.cors_origins:  # type: ignore[attr-defined]
                return {
                    "Access-Control-Allow-Origin": origin,
                    "Vary": "Origin",
                    "Access-Control-Allow-Headers": "Content-Type, X-Request-ID, If-None-Match",
                    "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
                    "Access-Control-Expose-Headers": "X-Request-ID, X-Ambient-API-Version, ETag",
                }
            return {}

        def _serve_ui(self, *, head: bool = False) -> bool:
            asset = resolve_ui_asset(self.path, self.headers.get("Accept"))
            if asset is None:
                return False
            try:
                size = asset.path.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", asset.content_type)
                self.send_header("Content-Length", str(size))
                self.send_header("Cache-Control", asset.cache_control)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("X-Ambient-API-Version", API_VERSION)
                self.end_headers()
                if not head:
                    with asset.path.open("rb") as handle:
                        shutil.copyfileobj(handle, self.wfile)
                return True
            except (FileNotFoundError, BrokenPipeError, ConnectionResetError, OSError):
                return False

        def _serve_preview_media(self, *, head: bool = False) -> bool:
            path = urlparse(self.path).path.rstrip("/")
            parts = [p for p in path.split("/") if p]
            if len(parts) != 5 or parts[:3] != ["api", "v1", "audio-previews"] or parts[4] != "media":
                return False
            lease_id = parts[3]
            lease = get_capture_exclusion_lease(self.server.cfg.storage.database_path, lease_id)  # type: ignore[attr-defined]
            if not lease:
                self._send(_error("preview_not_found", "Preview introuvable", status=404), head=head); return True
            if lease.get("state") not in {"active", "releasing"}:
                status = 410 if lease.get("state") in {"expired", "released"} else 409
                code = "preview_expired" if status == 410 else "preview_not_active"
                self._send(_error(code, "Preview expirée ou inactive", status=status), head=head); return True
            if str(lease.get("reason") or "") == "session-audio-preview":
                try:
                    media_path = archive_media_path(self.server.cfg, int(lease.get("audio_archive_id") or 0))  # type: ignore[attr-defined]
                except (KeyError, FileNotFoundError, ValueError):
                    self._send(_error("session_audio_not_available", "Audio retenu indisponible", status=409), head=head); return True
            else:
                sample = get_speaker_audio_sample(self.server.cfg.storage.database_path, int(lease["sample_id"]))  # type: ignore[attr-defined]
                media_path = Path(str(sample.get("audio_path") if sample else ""))
                if not media_path.is_file():
                    self._send(_error("sample_not_previewable", "Audio du sample indisponible", status=409), head=head); return True
            size = media_path.stat().st_size
            start, end = 0, max(0, size-1)
            status_code = 200
            range_header = self.headers.get("Range")
            if range_header and range_header.startswith("bytes="):
                try:
                    spec = range_header[6:].split(",",1)[0]
                    left,right = spec.split("-",1)
                    if left:
                        start = int(left); end = int(right) if right else end
                    elif right:
                        length = int(right); start = max(0,size-length)
                    if start < 0 or start >= size or end < start:
                        raise ValueError
                    end = min(end,size-1); status_code = 206
                except ValueError:
                    self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.send_header("Content-Length","0"); self.end_headers(); return True
            length = max(0,end-start+1)
            self.send_response(status_code)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Ambient-API-Version", API_VERSION)
            if status_code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            for key,value in self._cors_headers().items(): self.send_header(key,value)
            self.end_headers()
            if not head:
                try:
                    with media_path.open("rb") as handle:
                        handle.seek(start)
                        remaining=length
                        while remaining>0:
                            chunk=handle.read(min(65536,remaining))
                            if not chunk: break
                            self.wfile.write(chunk); remaining-=len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            return True

        def _send(self, response: ApiResponse, *, head: bool = False) -> None:
            request_id = self.headers.get("X-Request-ID") or uuid.uuid4().hex
            headers = dict(response.headers or {})
            content_type = headers.pop("Content-Type", "application/json; charset=utf-8")
            cache_control = headers.pop(
                "Cache-Control",
                cache_control_for_request(self.command, self.path, response.status),
            )
            body = response.body
            if content_type.startswith("application/json"):
                if isinstance(body, dict) and "error" in body and isinstance(body["error"], dict):
                    body = dict(body)
                    body["error"] = dict(body["error"])
                    body["error"].setdefault("request_id", request_id)
                raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            else:
                raw = str(body or "").encode("utf-8")

            etag = headers.pop("ETag", None)
            if response.status == 200 and self.command in {"GET", "HEAD"} and cache_uses_validator(cache_control):
                etag = etag or etag_for_bytes(raw)
                if if_none_match_matches(self.headers.get("If-None-Match"), etag):
                    self.send_response(304)
                    self.send_header("Content-Length", "0")
                    self.send_header("X-Request-ID", request_id)
                    self.send_header("X-Ambient-API-Version", API_VERSION)
                    self.send_header("Cache-Control", cache_control)
                    self.send_header("ETag", etag)
                    for key, value in self._cors_headers().items():
                        self.send_header(key, value)
                    for key, value in headers.items():
                        self.send_header(key, value)
                    self.end_headers()
                    return

            self.send_response(response.status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("X-Request-ID", request_id)
            self.send_header("X-Ambient-API-Version", API_VERSION)
            self.send_header("Cache-Control", cache_control)
            if etag:
                self.send_header("ETag", etag)
            for key, value in self._cors_headers().items():
                self.send_header(key, value)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if not head:
                self.wfile.write(raw)

        def _body(self) -> Any:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return None
            raw = self.rfile.read(min(length, max(2_000_000, int(cfg.attachments.max_upload_mb) * 1024 * 1024 * 2)))
            if not raw:
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ValueError("Corps JSON invalide")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            for key, value in self._cors_headers().items(): self.send_header(key, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if self._serve_preview_media():
                return
            if urlparse(self.path).path.rstrip("/") == "/api/v1/events":
                self._events()
                return
            if self._serve_ui():
                return
            self._send(app.dispatch("GET", self.path))

        def do_HEAD(self) -> None:  # noqa: N802
            if self._serve_preview_media(head=True):
                return
            if self._serve_ui(head=True):
                return
            response = app.dispatch("GET", self.path)
            self._send(response, head=True)

        def do_POST(self) -> None:  # noqa: N802
            try:
                body = self._body()
            except ValueError as exc:
                self._send(_error("invalid_json", str(exc)))
                return
            self._send(app.dispatch("POST", self.path, body))

        def do_PATCH(self) -> None:  # noqa: N802
            try:
                body = self._body()
            except ValueError as exc:
                self._send(_error("invalid_json", str(exc)))
                return
            self._send(app.dispatch("PATCH", self.path, body))

        def do_DELETE(self) -> None:  # noqa: N802
            self._send(app.dispatch("DELETE", self.path))

        def _events(self) -> None:
            origin = self._origin()
            if origin and origin not in self.server.cfg.api.cors_origins:  # type: ignore[attr-defined]
                self._send(_error("cors_denied", "Origin non autorisée", status=403))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("X-Ambient-API-Version", API_VERSION)
            for key, value in self._cors_headers().items(): self.send_header(key, value)
            self.end_headers()
            cursor = event_cursor(cfg.storage.database_path)
            self.wfile.write(f"event: ready\ndata: {json.dumps({'cursor': cursor, 'api_version': API_VERSION})}\n\n".encode())
            self.wfile.flush()
            try:
                while True:
                    time.sleep(max(0.25, float(cfg.api.sse_poll_seconds)))
                    nxt = event_cursor(cfg.storage.database_path)
                    events: list[tuple[str, dict[str, Any]]] = []
                    if nxt["session_id"] != cursor["session_id"]:
                        events.append(("sessions.changed", {"latest_session_id": nxt["session_id"]}))
                    if nxt["segment_id"] != cursor["segment_id"] or nxt.get("transcript_change_id") != cursor.get("transcript_change_id"):
                        events.append(("transcript.changed", {"latest_segment_id": nxt["segment_id"]}))
                    if nxt["speaker_updated_at"] != cursor["speaker_updated_at"] or nxt.get("speakers_change_id") != cursor.get("speakers_change_id"):
                        events.append(("speakers.changed", {"updated_at": nxt["speaker_updated_at"]}))
                    if not events:
                        self.wfile.write(b": keepalive\n\n")
                    else:
                        for name, payload in events:
                            payload["cursor"] = nxt
                            self.wfile.write(f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                        cursor = nxt
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    server = ApiServer((cfg.api.host, cfg.api.port), Handler)
    server.cfg = cfg  # type: ignore[attr-defined]
    try:
        print(f"Ambient API v{API_VERSION} sur http://{cfg.api.host}:{cfg.api.port}/api/v1")
        print(f"Swagger: http://{cfg.api.host}:{cfg.api.port}/docs")
        print(f"UI: http://{cfg.api.host}:{cfg.api.port}/ (si un bundle UI est installé)")
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
