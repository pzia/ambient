from __future__ import annotations

from pathlib import Path
from typing import Any

from .audio import choose_default_source, dual_capture, list_audio
from .config import AppConfig
from .doctor import collect_doctor
from .importer import import_probe
from .providers import find_asr_models, list_models
from .stt_backends import create_stt_backend, stt_backend_catalog
from .diarization import create_diarization_backend, diarization_backend_catalog
from .storage import initialize_database
from .util import now_iso, secure_temp_dir


def run_verification(
    config: AppConfig,
    *,
    capture_seconds: float = 0,
    microphone: str | None = None,
    system_monitor: str | None = None,
    import_audio: Path | None = None,
    provider_audio: Path | None = None,
    retain_capture_dir: Path | None = None,
) -> dict[str, Any]:
    report: dict[str, Any] = {"started_at": now_iso(), "steps": {}}
    doctor = collect_doctor(config)
    report["steps"]["doctor"] = doctor

    try:
        inventory = list_audio()
        report["steps"]["audio_inventory"] = {"ok": True, **inventory}
    except Exception as exc:
        inventory = None
        report["steps"]["audio_inventory"] = {"ok": False, "error": str(exc)}

    report["steps"]["database"] = initialize_database(config.storage.database_path)

    if capture_seconds > 0 and inventory:
        mic = microphone or choose_default_source("microphone", inventory)
        monitor = system_monitor or choose_default_source("system-monitor", inventory)
        if retain_capture_dir:
            capture_dir = retain_capture_dir; holder = None
        else:
            holder = secure_temp_dir(prefix="verify-"); capture_dir = Path(holder.name)
        try:
            report["steps"]["dual_capture"] = dual_capture(mic, monitor, capture_seconds, config.audio, capture_dir, delete_after=retain_capture_dir is None)
        finally:
            if holder: holder.cleanup()

    if import_audio:
        try: report["steps"]["import_probe"] = import_probe(import_audio, config)
        except Exception as exc: report["steps"]["import_probe"] = {"ok": False, "error": str(exc)}

    try:
        report["steps"]["stt_backends"] = stt_backend_catalog(config, probe_selected=False)
        backend = create_stt_backend(config)
        ready = backend.ready()
        report["steps"]["stt_backend"] = {"ok": ready, **backend.snapshot()}
        # Conserver l'inventaire /v1/models historique quand le backend distant est sélectionné.
        if config.speech.backend == "provider":
            provider_name = config.speech.provider
            provider = config.provider(provider_name)
            if provider.base_url and provider.api_key:
                models_payload = list_models(config, provider_name)
                asr = find_asr_models(models_payload)
                report["steps"]["provider_models"] = {"ok": bool(asr), "provider": provider_name, "configured_model": (config.speech.provider_model or config.speech.model), "asr_models": asr}
            else:
                report["steps"]["provider_models"] = {"ok": False, "skipped": True, "reason": "provider ou credentials non configurés"}
        if provider_audio:
            if not ready:
                raise RuntimeError(f"Backend STT indisponible: {backend.snapshot()}")
            result = backend.transcribe(provider_audio, model=config.speech.model, language=config.speech.language, response_format=config.speech.response_format)
            report["steps"]["provider_transcription"] = {"ok": True, "backend": config.speech.backend, "result": result}
    except Exception as exc:
        report["steps"]["stt_backend"] = {"ok": False, "error": str(exc)}
        if provider_audio:
            report["steps"]["provider_transcription"] = {"ok": False, "error": str(exc)}

    try:
        report["steps"]["diarization_backends"] = diarization_backend_catalog(config, probe_selected=False)
        diarizer = create_diarization_backend(config)
        diar_ready = diarizer.ready()
        report["steps"]["diarization_backend"] = {"ok": diar_ready, **diarizer.snapshot()}
    except Exception as exc:
        report["steps"]["diarization_backend"] = {"ok": False, "error": str(exc)}

    required_steps = ["doctor", "audio_inventory", "database"]
    report["ok"] = all(bool(report["steps"][step].get("ok")) for step in required_steps)
    if capture_seconds > 0: report["ok"] = report["ok"] and bool(report["steps"].get("dual_capture", {}).get("ok"))
    if import_audio: report["ok"] = report["ok"] and bool(report["steps"].get("import_probe", {}).get("ok"))
    if provider_audio: report["ok"] = report["ok"] and bool(report["steps"].get("provider_transcription", {}).get("ok"))
    report["finished_at"] = now_iso()
    return report
