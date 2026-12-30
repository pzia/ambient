from __future__ import annotations

import argparse
import json
import getpass
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import __version__
from .api import serve_api
from .api_performance import benchmark_api
from .audio import capture_source, choose_default_source, dual_capture, format_audio_inventory, list_audio, temporary_capture_path
from .config import default_config_path, load_config
from .control import read_status, set_paused, capture_state, set_recording_enabled, set_live_transcription_preference
from .contract_release import build_contract_release
from .daemon import run_daemon
from .doctor import collect_doctor, format_doctor
from .importer import import_probe, import_recording
from .providers import ProviderError, find_asr_models, find_text_models, list_models, provider_client
from .stt_backends import create_stt_backend, stt_backend_catalog
from .stt_comparison import configured_stt_targets, compare_stt_models
from .stt_selection import set_stt_profile, stt_model_catalog, stt_selection_status
from .diarization import create_diarization_backend, diarization_backend_catalog, apply_diarization_to_payload
from .refinement import refine_session
from .reset_data import reset_data
from .storage import get_session, initialize_database, list_open_audio_streams, list_sessions, queue_stats, asr_stats, reconcile_session_speakers, rename_session, search_segments, set_speaker_alias, speaker_clusters, list_speaker_profiles, get_speaker_profile, rename_speaker_profile, set_stt_mode, get_stt_mode, get_provider_block, clear_provider_block, protect_pending_speech_jobs, global_metrics, merge_speaker_profiles, split_speaker_profile, list_speaker_operations, undo_speaker_operation, prune_ghost_sessions, set_capture_source_preferences, speech_backlog_status, hallucination_guard_stats, stt_routing_stats
from .supervisor import supervise_pipewire
from .streams import targets_snapshot, capture_source_inventory
from .util import default_install_root, json_dump, now_iso, xdg_config_home
from .verification import run_verification
from .webui import install_ui_bundle, ui_status
from .attachments import add_attachment_file, list_attachments, update_attachment, remove_attachment
from .documents import generate_session_document
from .batch import batch_status, enqueue_all_closed_sessions, enqueue_session_batch, compare_batch_to_live
from .speaker_intelligence import suggest_identities
from .speaker_backoffice import rematch_session_speakers, rematch_all_unresolved, list_rematch_suggestions, legacy_prune_candidates, prune_legacy_profiles, accept_rematch_suggestion, reject_rematch_suggestion
from .segment_corrections import split_segment, undo_segment_split, list_segment_split_operations
from .storage import list_session_documents, get_session_document, list_identity_suggestions, delete_pending_batch_transcription, promote_batch_transcription, request_batch_cancel, prune_completed_batch_checkpoints
from .speaker_recognition import recognition_status, benchmark_speaker_model, reindex_speaker_samples
from .runtime_env import install_speaker_neural_package, install_stt_whisper_package, install_stt_whisper_model, runtime_environment_status
from .retention import session_audio_status, set_session_audio_retained, retention_global_status, enforce_retention_policy
from .data_migration import storage_status, migrate_storage
from .cli_registry import COMMAND_REGISTRARS

SERVICE = "ambient-transcriber.service"
API_SERVICE = "ambient-transcriber-api.service"


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, help="Fichier TOML de configuration")
    parser.add_argument("--json", action="store_true", help="Sortie JSON")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ambient-transcriber", description="Transcription continue PipeWire avec providers configurables")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for register in COMMAND_REGISTRARS:
        register(sub, _add_common)
    return parser


def _print(data: Any, *, as_json: bool, text: str | None = None) -> None:
    if as_json or text is None: print(json_dump(data))
    else: print(text)


def _find_project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "VERSION").is_file() and (parent / "scripts" / "update_from_zip.py").is_file(): return parent
    raise RuntimeError("Racine du projet introuvable")


def _systemctl(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", "--user", *args], text=True, check=check)


def _service_active() -> bool:
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", SERVICE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def _status(cfg) -> dict[str, Any]:
    runtime = read_status(cfg)
    try:
        inventory = list_audio()
        audio = {"default_source": inventory.get("default_source"), "default_sink": inventory.get("default_sink")}
    except Exception as exc:
        audio = {"error": str(exc)}
    return {"service_active": _service_active(), "runtime": runtime, "audio": audio, "open_streams": list_open_audio_streams(cfg.storage.database_path), "queue": queue_stats(cfg.storage.database_path), "database": str(cfg.storage.database_path)}


def _write_key(cfg, provider_name: str, from_env: bool) -> Path:
    provider = cfg.provider(provider_name)
    value = os.environ.get(provider.api_key_env) if from_env else getpass.getpass(f"Clé API ({provider.api_key_env}): ")
    if not value: raise ValueError("Clé vide")
    target = xdg_config_home() / "ambient-transcriber" / "secrets.env"
    target.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, str] = {}
    if target.is_file():
        for line in target.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1); existing[k.strip()] = v.strip().strip('"')
    existing[provider.api_key_env] = value
    lines = []
    for key, raw in sorted(existing.items()):
        escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{key}="{escaped}"')
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.chmod(0o600)
    return target


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "config-path": print(default_config_path()); return 0
    if args.command == "ui-install":
        try:
            print(json_dump(install_ui_bundle(args.zip, expected_sha256=args.sha256, allow_reinstall=args.allow_reinstall))); return 0
        except (ValueError, FileNotFoundError) as exc:
            print(f"Erreur: {exc}", file=sys.stderr); return 10
    if args.command == "ui-status": print(json_dump(ui_status())); return 0
    if args.command == "contract-release":
        try:
            print(json_dump(build_contract_release(args.output))); return 0
        except (RuntimeError, OSError) as exc:
            print(f"Erreur: {exc}", file=sys.stderr); return 10
    if args.command == "speaker-neural-install":
        try:
            print(json_dump(install_speaker_neural_package(upgrade=args.upgrade,dry_run=args.dry_run))); return 0
        except RuntimeError as exc:
            print(f"Erreur: {exc}", file=sys.stderr); return 10
    if args.command == "stt-whisper-install":
        try:
            print(json_dump(install_stt_whisper_package(upgrade=args.upgrade,dry_run=args.dry_run))); return 0
        except RuntimeError as exc:
            print(f"Erreur: {exc}", file=sys.stderr); return 10
    if args.command == "python-env-status":
        print(json_dump(runtime_environment_status())); return 0
    if args.command in {"start", "stop", "restart"}:
        # La commande générique pilote l'ensemble applicatif (daemon + API).
        _systemctl(args.command, SERVICE, API_SERVICE, check=True); return 0
    if args.command in {"daemon-start", "daemon-stop", "daemon-restart"}:
        action=args.command.split("-",1)[1]; _systemctl(action, SERVICE, check=True); return 0
    if args.command in {"api-start", "api-stop", "api-restart"}:
        action=args.command.split("-",1)[1]; _systemctl(action, API_SERVICE, check=True); return 0
    if args.command == "enable":
        _systemctl("enable", "--now", SERVICE, API_SERVICE, check=True); return 0
    if args.command == "disable":
        _systemctl("disable", "--now", SERVICE, API_SERVICE, check=True); return 0
    if args.command == "logs":
        return subprocess.call(["journalctl", "--user", "-u", SERVICE, "-u", API_SERVICE, "-n", str(args.lines), "-f"])

    cfg = load_config(getattr(args, "config", None))
    if args.command == "stt-whisper-model-install":
        try:
            output = args.output_dir or (cfg.storage.hot_root / "models" / "whisper" / str(args.model))
            print(json_dump(install_stt_whisper_model(args.model, output, dry_run=args.dry_run))); return 0
        except RuntimeError as exc:
            print(f"Erreur: {exc}", file=sys.stderr); return 10
    try:
        if args.command == "configure-key":
            target = _write_key(cfg, args.provider, args.from_env); print(f"Clé enregistrée dans {target} (0600)"); print("Redémarrer le service: ambient-transcriber restart"); return 0
        if args.command == "doctor":
            report = collect_doctor(cfg); _print(report, as_json=args.json, text=format_doctor(report)); return 0 if report["ok"] else 2
        if args.command == "audio-list":
            inventory = list_audio(); _print(inventory, as_json=args.json, text=format_audio_inventory(inventory)); return 0
        if args.command == "streams":
            payload = targets_snapshot(cfg); _print(payload, as_json=True, text=None); return 0
        if args.command == "status":
            payload = _status(cfg); _print(payload, as_json=args.json, text=json_dump(payload)); return 0
        if args.command == "provider-status":
            name = cfg.speech.provider
            pcfg = cfg.provider(name)
            payload = {"provider": name, "type": pcfg.type, "base_url_configured": bool(pcfg.base_url.strip()), "credentials_present": bool(pcfg.api_key)}
            try:
                raw = provider_client(cfg, name).probe(); payload["reachable"] = True; payload["models_response_type"] = type(raw).__name__
            except ProviderError as exc:
                payload.update({"reachable": False, "error": str(exc), "error_kind": exc.kind, "status_code": exc.status_code})
            print(json_dump(payload)); return 0 if payload.get("reachable") else 5
        if args.command == "run": return run_daemon(cfg)
        if args.command == "api-serve": return serve_api(cfg)
        if args.command == "api-benchmark":
            print(json_dump(benchmark_api(cfg, endpoints=args.api_endpoints, iterations=args.iterations, warmup=args.warmup, session_id=args.session_id))); return 0
        if args.command == "pause": print(json_dump(set_paused(cfg, True))); return 0
        if args.command == "resume": print(json_dump(set_paused(cfg, False))); return 0
        if args.command == "capture-state": print(json_dump(capture_state(cfg))); return 0
        if args.command == "record":
            print(json_dump(set_recording_enabled(cfg, args.state in {"start","on"}))); return 0
        if args.command == "live-transcription":
            print(json_dump(set_live_transcription_preference(cfg, args.state == "on"))); return 0
        if args.command == "stt-pause":
            print(json_dump(set_stt_mode(cfg.storage.database_path, "record-only"))); return 0
        if args.command == "stt-resume":
            cleared = clear_provider_block(cfg.storage.database_path, cfg.speech.provider) if args.force_provider else False
            result = set_stt_mode(cfg.storage.database_path, "active"); result["provider_block_cleared"] = cleared
            print(json_dump(result)); return 0
        if args.command == "stt-status":
            runtime = read_status(cfg)
            print(json_dump({
                "stt_mode": get_stt_mode(cfg.storage.database_path),
                "backend": cfg.speech.backend,
                "backend_status": runtime.get("stt_backend") if isinstance(runtime, dict) else None,
                "provider_block": get_provider_block(cfg.storage.database_path, cfg.speech.provider) if cfg.speech.backend == "provider" else None,
                "queue": queue_stats(cfg.storage.database_path),
                "selection": stt_selection_status(cfg, runtime),
            })); return 0
        if args.command == "stt-list":
            print(json_dump(stt_model_catalog(cfg))); return 0
        if args.command == "stt-set":
            print(json_dump(set_stt_profile(cfg, scope=args.scope, model_id=args.model_id, persist=True))); return 0
        if args.command == "stt-backends":
            print(json_dump(stt_backend_catalog(cfg, probe_selected=True))); return 0
        if args.command == "stt-routing-status":
            runtime = read_status(cfg)
            snap = runtime.get("stt_routing") if isinstance(runtime, dict) else None
            if not isinstance(snap, dict):
                r = cfg.speech.routing
                snap = {"mode": r.mode, "backlog": speech_backlog_status(cfg.storage.database_path),
                        "thresholds": {"offload_after_audio_seconds": r.offload_after_audio_seconds,
                                       "offload_after_oldest_seconds": r.offload_after_oldest_seconds,
                                       "recover_below_audio_seconds": r.recover_below_audio_seconds}}
            print(json_dump(snap)); return 0
        if args.command == "stt-routing-stats":
            result = stt_routing_stats(cfg.storage.database_path, session_id=args.session, limit=max(0, args.limit))
            result["mode"] = str(cfg.speech.routing.mode or "fixed")
            result["overflow_provider"] = str(cfg.speech.routing.overflow_provider or cfg.speech.provider or "main")
            print(json_dump(result)); return 0
        if args.command == "stt-hallucination-status":
            guard = cfg.speech.hallucination_guard
            result = hallucination_guard_stats(cfg.storage.database_path, session_id=args.session, limit=max(0, args.limit))
            result.update({
                "enabled": guard.enabled,
                "mode": "known-pattern-plus-weak-signal" if guard.require_weak_signal else "known-pattern",
                "drop_non_lexical": guard.drop_non_lexical,
                "thresholds": {
                    "max_avg_word_probability": guard.max_avg_word_probability,
                    "min_no_speech_probability": guard.min_no_speech_probability,
                    "max_avg_logprob": guard.max_avg_logprob,
                    "max_speech_ratio": guard.max_speech_ratio,
                },
            })
            print(json_dump(result)); return 0
        if args.command == "capture-sources":
            print(json_dump({"items": capture_source_inventory(cfg), "active_targets": targets_snapshot(cfg).get("targets", [])})); return 0
        if args.command == "capture-source-set":
            enabled = args.state in {"on","true","1"}
            prefs = set_capture_source_preferences(cfg.storage.database_path, [{"key": args.key, "enabled": enabled}])
            print(json_dump({"preferences": prefs, "items": capture_source_inventory(cfg)})); return 0
        if args.command == "stt-comparison-targets":
            print(json_dump({"items": configured_stt_targets(cfg)})); return 0
        if args.command == "diarization-status":
            runtime = read_status(cfg)
            print(json_dump({
                "backend": cfg.speaker.diarization.backend,
                "required": cfg.speaker.diarization.required,
                "backend_status": runtime.get("diarization_backend") if isinstance(runtime, dict) else None,
            })); return 0
        if args.command == "diarization-backends":
            print(json_dump(diarization_backend_catalog(cfg, probe_selected=True))); return 0

        if args.command == "capture-probe":
            inventory = list_audio(); source = args.source or choose_default_source(args.kind, inventory)
            holder, output = (None, args.output) if args.output else temporary_capture_path(f"{args.kind}.wav")
            try:
                result = capture_source(source, output, args.seconds, cfg.audio, backend=args.backend, delete_after=args.output is None)
                payload = asdict(result); _print(payload, as_json=True, text=None); return 0 if result.metrics and not result.metrics.likely_silent else 3
            finally:
                if holder: holder.cleanup()

        if args.command == "dual-capture-probe":
            inventory = list_audio(); microphone = args.microphone or choose_default_source("microphone", inventory); monitor = args.system_monitor or choose_default_source("system-monitor", inventory)
            if args.output_dir: holder = None; output_dir = args.output_dir
            else:
                from .util import secure_temp_dir
                holder = secure_temp_dir(prefix="dual-"); output_dir = Path(holder.name)
            try:
                result = dual_capture(microphone, monitor, args.seconds, cfg.audio, output_dir, delete_after=args.output_dir is None); print(json_dump(result)); return 0 if result["ok"] else 3
            finally:
                if holder: holder.cleanup()

        if args.command == "import-probe": print(json_dump(import_probe(args.audio, cfg, keep_normalized=args.keep_normalized))); return 0
        if args.command == "import": print(json_dump(import_recording(args.audio, cfg, title=args.title, recorded_at=args.recorded_at))); return 0

        if args.command == "models":
            if cfg.speech.backend != "provider" and args.provider is None:
                print(json_dump(stt_backend_catalog(cfg, probe_selected=True))); return 0
            provider_name = args.provider or cfg.speech.provider
            raw = list_models(cfg, provider_name)
            result = {"provider": provider_name, "configured_asr": cfg.speech.model, "asr_models": find_asr_models(raw), "text_models": find_text_models(raw)}
            print(json_dump(result)); return 0
        if args.command == "stt-compare":
            reference = args.reference.read_text(encoding="utf-8") if args.reference else None
            payload = compare_stt_models(cfg, args.audio, target_ids=args.targets, reference_text=reference, repetitions=args.runs, warmup=args.warmup)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json_dump(payload) + "\n", encoding="utf-8")
            print(json_dump(payload)); return 0 if payload.get("completed_count") else 5
        if args.command == "reference-benchmark":
            from .reference_benchmark import format_reference_benchmark_summary, format_reference_benchmark_suite_summary, run_reference_benchmark, run_reference_benchmark_suite
            samples=max(1,min(20,int(args.samples)))
            if samples > 1 and args.start is not None:
                raise ValueError("--start n'est compatible qu'avec --samples 1")
            if samples > 1:
                payload = run_reference_benchmark_suite(
                    cfg, work_dir=args.work_dir, output_json=args.output, samples=samples, duration=args.duration,
                    speakers=args.speakers, meeting=args.meeting, selection=args.selection, repetitions=args.runs, warmup=args.warmup, target_ids=args.targets,
                )
            else:
                payload = run_reference_benchmark(
                    cfg, work_dir=args.work_dir, output_json=args.output, duration=args.duration, speakers=args.speakers,
                    meeting=args.meeting, start=args.start, selection=args.selection, repetitions=args.runs, warmup=args.warmup, target_ids=args.targets,
                )
            if args.json:
                print(json_dump(payload))
            else:
                print(format_reference_benchmark_suite_summary(payload) if samples > 1 else format_reference_benchmark_summary(payload))
            completed = ((payload.get("aggregate") or {}).get("stt") if samples > 1 else (payload.get("stt") or {}).get("completed_count"))
            return 0 if completed else 5
        if args.command == "transcribe":
            client = create_stt_backend(cfg)
            if not client.ready():
                raise ProviderError(f"Backend STT indisponible: {client.snapshot()}", kind="configuration")
            payload = client.transcribe(args.audio, model=cfg.speech.model, language=cfg.speech.language, response_format=args.response_format or cfg.speech.response_format)
            if isinstance(payload, dict):
                segments = [x for x in (payload.get("segments") or []) if isinstance(x, dict)]
                if not any(str(x.get("speaker") or "").strip() for x in segments):
                    diarizer = create_diarization_backend(cfg)
                    if str(cfg.speaker.diarization.backend or "off").lower() not in {"off", "none", "disabled", ""} and diarizer.ready():
                        payload = apply_diarization_to_payload(payload, diarizer.diarize(args.audio))
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(payload if isinstance(payload, str) else json_dump(payload) + "\n", encoding="utf-8")
            _print(payload, as_json=not isinstance(payload, str), text=payload if isinstance(payload, str) else None); return 0
        if args.command == "diarize":
            diarizer = create_diarization_backend(cfg)
            if not diarizer.ready():
                raise ProviderError(f"Backend diarisation indisponible: {diarizer.snapshot()}", kind="configuration")
            payload = {"backend": diarizer.engine_name(), "segments": diarizer.diarize(args.audio)}
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json_dump(payload) + "\n", encoding="utf-8")
            print(json_dump(payload)); return 0

        if args.command == "db-init": print(json_dump(initialize_database(args.path or cfg.storage.database_path))); return 0
        if args.command == "audio-retention-status":
            print(json_dump(session_audio_status(cfg,args.session) if args.session else retention_global_status(cfg))); return 0
        if args.command == "session-audio-retain":
            print(json_dump(set_session_audio_retained(cfg,args.session_id,True))); return 0
        if args.command == "session-audio-release":
            result=set_session_audio_retained(cfg,args.session_id,False)
            if args.purge_now: result["gc"]=enforce_retention_policy(cfg)
            print(json_dump(result)); return 0
        if args.command == "storage-status":
            print(json_dump(storage_status(cfg))); return 0
        if args.command == "storage-migrate":
            if not args.dry_run and not args.yes:
                raise ValueError("storage-migrate requiert --yes (ou utiliser --dry-run)")
            print(json_dump(migrate_storage(cfg,args.target,dry_run=args.dry_run,remove_source=args.remove_source,config_path=getattr(args,"config",None)))); return 0
        if args.command == "reset-data":
            if not args.yes:
                if not sys.stdin.isatty():
                    raise ValueError("reset-data requiert --yes hors terminal interactif")
                answer = input("Supprimer TOUTES les données Ambient (sessions, transcripts, speakers, jobs, samples) ? [y/N] ").strip().lower()
                if answer not in {"y","yes","o","oui"}:
                    print("Annulé."); return 0
            print(json_dump(reset_data(cfg))); return 0
        if args.command == "sessions": print(json_dump(list_sessions(cfg.storage.database_path, limit=args.limit))); return 0
        if args.command == "asr-stats": print(json_dump(asr_stats(cfg.storage.database_path, session_id=args.session))); return 0
        if args.command == "metrics": print(json_dump(global_metrics(cfg.storage.database_path, temp_root=cfg.audio.temp_root))); return 0
        if args.command == "endurance-report":
            report = global_metrics(cfg.storage.database_path, temp_root=cfg.audio.temp_root, hours=args.hours)
            report["ghost_sessions_prunable"] = report.get("ghost_session_candidates", 0)
            report["assessment"] = {"backlog_present": report["backlog_chunks"] > 0, "provider_blocked": bool(report["provider_blocks"]), "spool_near_limit": report["spool_bytes"] >= int(cfg.audio.max_temp_mb*1024*1024*0.8)}
            print(json_dump(report)); return 0
        if args.command == "session-show":
            payload = get_session(cfg.storage.database_path, args.session_id)
            if not payload: print(f"Session {args.session_id} introuvable", file=sys.stderr); return 4
            print(json_dump(payload)); return 0
        if args.command == "session-rename": rename_session(cfg.storage.database_path, args.session_id, args.title); return 0
        if args.command == "search": print(json_dump(search_segments(cfg.storage.database_path, args.query, limit=args.limit))); return 0
        if args.command == "speaker-set": set_speaker_alias(cfg.storage.database_path, args.session_id, args.speaker, args.name); return 0
        if args.command == "speaker-map": print(json_dump(speaker_clusters(cfg.storage.database_path, args.session_id))); return 0
        if args.command == "speaker-reconcile": print(json_dump(reconcile_session_speakers(cfg.storage.database_path, args.session_id))); return 0
        if args.command == "refine-session": print(json_dump(refine_session(cfg, args.session_id, force=args.force))); return 0
        if args.command == "speakers": print(json_dump(list_speaker_profiles(cfg.storage.database_path))); return 0
        if args.command == "speaker-show":
            profile = get_speaker_profile(cfg.storage.database_path, args.profile_id)
            if not profile: raise ValueError(f"Profil speaker {args.profile_id} introuvable")
            print(json_dump(profile)); return 0
        if args.command == "speaker-name": rename_speaker_profile(cfg.storage.database_path, args.profile_id, args.name); return 0
        if args.command == "speaker-merge": print(json_dump(merge_speaker_profiles(cfg.storage.database_path, args.source_profile_id, args.target_profile_id))); return 0
        if args.command == "speaker-split": print(json_dump(split_speaker_profile(cfg.storage.database_path, args.profile_id, args.session_id, args.speaker_cluster, display_name=args.name))); return 0
        if args.command == "speaker-ops": print(json_dump(list_speaker_operations(cfg.storage.database_path, profile_id=args.profile, limit=args.limit))); return 0
        if args.command == "speaker-undo": print(json_dump(undo_speaker_operation(cfg.storage.database_path, args.operation_id))); return 0
        if args.command == "speaker-suggest-identities":
            prompt=args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else None
            print(json_dump(suggest_identities(cfg,args.session_id,custom_prompt=prompt))); return 0
        if args.command == "speaker-identity-suggestions": print(json_dump(list_identity_suggestions(cfg.storage.database_path,args.session_id))); return 0
        if args.command == "speaker-rematch-session": print(json_dump(rematch_session_speakers(cfg.storage.database_path,args.session_id,threshold=args.threshold,min_margin=args.min_margin,dry_run=args.dry_run))); return 0
        if args.command == "speaker-rematch-unresolved": print(json_dump(rematch_all_unresolved(cfg.storage.database_path,threshold=args.threshold,min_margin=args.min_margin,dry_run=args.dry_run))); return 0
        if args.command == "speaker-rematch-suggestions": print(json_dump(list_rematch_suggestions(cfg.storage.database_path,args.session_id,current_only=not args.all))); return 0
        if args.command == "speaker-rematch-accept": print(json_dump(accept_rematch_suggestion(cfg.storage.database_path,args.session_id,args.suggestion_id))); return 0
        if args.command == "speaker-rematch-reject": print(json_dump(reject_rematch_suggestion(cfg.storage.database_path,args.session_id,args.suggestion_id))); return 0
        if args.command == "speaker-prune-legacy":
            ids=[int(x) for x in args.ids.split(',') if x.strip()] if args.ids else [int(x['id']) for x in legacy_prune_candidates(cfg.storage.database_path) if x.get('safe')]
            if args.dry_run or not args.yes:
                print(json_dump(prune_legacy_profiles(cfg.storage.database_path,ids,dry_run=True))); return 0
            print(json_dump(prune_legacy_profiles(cfg.storage.database_path,ids,dry_run=False))); return 0
        if args.command == "speaker-recognition-status":
            status=recognition_status(cfg.storage.database_path,backend=cfg.speaker.backend,neural_model=cfg.speaker.neural_model,allow_download=cfg.speaker.neural_allow_download)
            status["python_environment"]=runtime_environment_status()
            print(json_dump(status)); return 0
        if args.command == "speaker-benchmark":
            model=args.model or (f"speakeronnx:{cfg.speaker.neural_model}" if cfg.speaker.backend in {"neural","hybrid"} else "portable-spectral-pitch-v1")
            print(json_dump(benchmark_speaker_model(cfg.storage.database_path,model=model,persist=not args.no_persist))); return 0
        if args.command == "speaker-neural-reindex":
            model=args.model or cfg.speaker.neural_model
            print(json_dump(reindex_speaker_samples(cfg.storage.database_path,model=model,allow_download=bool(args.allow_download or cfg.speaker.neural_allow_download),dry_run=args.dry_run,limit=args.limit))); return 0
        if args.command == "segment-split":
            payload=json.loads(args.parts_json.read_text(encoding="utf-8")); parts=payload.get('parts') if isinstance(payload,dict) else payload
            print(json_dump(split_segment(cfg.storage.database_path,args.segment_id,parts))); return 0
        if args.command == "segment-split-undo": print(json_dump(undo_segment_split(cfg.storage.database_path,args.operation_id))); return 0
        if args.command == "segment-splits": print(json_dump(list_segment_split_operations(cfg.storage.database_path,args.session_id))); return 0
        if args.command == "attachment-add": print(json_dump(add_attachment_file(cfg,args.session_id,args.file,kind=args.kind,enabled_for_llm=not args.disabled_for_llm))); return 0
        if args.command == "attachments": print(json_dump(list_attachments(cfg,args.session_id))); return 0
        if args.command == "attachment-enable": print(json_dump(update_attachment(cfg,args.attachment_id,enabled_for_llm=args.enabled=="true"))); return 0
        if args.command == "attachment-remove": print(json_dump(remove_attachment(cfg,args.attachment_id))); return 0
        if args.command == "render-session":
            prompt=args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else None
            doc=generate_session_document(cfg,args.session_id,mode=args.mode,custom_prompt=prompt,force=args.force)
            if args.output: args.output.expanduser().write_text(str(doc.get("markdown") or ""),encoding="utf-8")
            print(json_dump(doc)); return 0
        if args.command == "session-documents": print(json_dump(list_session_documents(cfg.storage.database_path,args.session_id))); return 0
        if args.command == "batch-status": print(json_dump(batch_status(cfg))); return 0
        if args.command == "batch-enqueue":
            if args.all or not args.batch_sessions:
                print(json_dump(enqueue_all_closed_sessions(cfg, force=args.force))); return 0
            out=[]
            for session_id in args.batch_sessions:
                out.append(enqueue_session_batch(cfg, session_id, force=args.force))
            print(json_dump({"created":out,"created_count":len(out)})); return 0
        if args.command == "batch-delete": print(json_dump(delete_pending_batch_transcription(cfg.storage.database_path,args.batch_id))); return 0
        if args.command == "batch-run-now":
            print(json_dump(enqueue_session_batch(cfg, args.session, force=args.force_new_version, run_now=True))); return 0
        if args.command == "batch-cancel": print(json_dump(request_batch_cancel(cfg.storage.database_path,args.batch_id))); return 0
        if args.command == "batch-compare": print(json_dump(compare_batch_to_live(cfg.storage.database_path,args.batch_id))); return 0
        if args.command == "batch-promote": print(json_dump(promote_batch_transcription(cfg.storage.database_path,args.batch_id,dry_run=args.dry_run))); return 0
        if args.command == "batch-checkpoints-prune":
            if args.dry_run:
                print(json_dump(prune_completed_batch_checkpoints(cfg.storage.database_path,limit=args.limit,dry_run=True))); return 0
            total_deleted=0; total_payload=0; last=None
            while True:
                last=prune_completed_batch_checkpoints(cfg.storage.database_path,limit=args.limit,dry_run=False)
                total_deleted += int(last.get("deleted",0)); total_payload += int(last.get("payload_bytes",0))
                if not args.all or int(last.get("completed_checkpoints_remaining",0)) <= 0 or int(last.get("deleted",0)) <= 0:
                    break
            out=dict(last or {}); out["deleted_total"]=total_deleted; out["payload_bytes_total"]=total_payload
            print(json_dump(out)); return 0

        if args.command == "verify":
            report = run_verification(cfg, capture_seconds=args.capture_seconds, microphone=args.microphone, system_monitor=args.system_monitor, import_audio=args.import_audio, provider_audio=args.provider_audio, retain_capture_dir=args.retain_capture_dir)
            report_path = args.report or Path.cwd() / f"verification-{now_iso().replace(':','').replace('+','_')}.json"; json_dump(report, report_path); print(json_dump(report)); print(f"Rapport écrit dans {report_path}", file=sys.stderr); return 0 if report["ok"] else 6
        if args.command == "supervise": return supervise_pipewire(args.log or cfg.storage.event_log_path, max_seconds=args.max_seconds)

        if args.command == "self-update":
            updater = _find_project_root() / "scripts" / "update_from_zip.py"
            command = [sys.executable, str(updater), str(args.zip), "--install-root", str(args.install_root)]
            if args.sha256: command += ["--sha256", args.sha256]
            if args.allow_downgrade: command.append("--allow-downgrade")
            if args.allow_reinstall: command.append("--allow-reinstall")
            if args.no_restart: command.append("--no-restart")
            return subprocess.call(command)
    except (RuntimeError, ValueError, FileNotFoundError, KeyError, ProviderError) as exc:
        print(f"Erreur: {exc}", file=sys.stderr); return 10
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
