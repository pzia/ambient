from __future__ import annotations

import array
import json
import math
import os
import signal
import subprocess
import threading
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import AudioConfig
from .util import CommandError, ensure_parent, run, secure_temp_dir, which


@dataclass(slots=True)
class AudioSource:
    index: str
    name: str
    description: str
    state: str
    sample_spec: str
    channel_map: str
    monitor_of_sink: str | None
    properties: dict[str, Any]
    default: bool = False

    @property
    def kind(self) -> str:
        name = self.name.lower()
        desc = self.description.lower()
        return "system-monitor" if (self.monitor_of_sink or name.endswith(".monitor") or desc.startswith("monitor of ")) else "microphone"


@dataclass(slots=True)
class AudioSink:
    index: str
    name: str
    description: str
    state: str
    sample_spec: str
    channel_map: str
    monitor_source: str | None
    properties: dict[str, Any]
    default: bool = False


@dataclass(slots=True)
class AudioMetrics:
    duration_seconds: float
    sample_rate: int
    channels: int
    sample_width_bytes: int
    frames: int
    rms: float
    peak: int
    peak_dbfs: float | None
    likely_silent: bool


@dataclass(slots=True)
class CaptureResult:
    source: str
    output: str
    backend: str
    command: list[str]
    returncode: int
    stderr: str
    metrics: AudioMetrics | None
    deleted: bool


def _pactl_json(kind: str) -> list[dict[str, Any]]:
    proc = run(["pactl", "-f", "json", "list", kind], timeout=15)
    payload = json.loads(proc.stdout or "[]")
    if not isinstance(payload, list):
        raise RuntimeError(f"Réponse pactl inattendue pour {kind}")
    return payload


def _default_name(kind: str) -> str | None:
    command = "get-default-source" if kind == "source" else "get-default-sink"
    proc = run(["pactl", command], timeout=5, check=False)
    value = (proc.stdout or "").strip()
    return value if proc.returncode == 0 and value else None


def list_audio() -> dict[str, Any]:
    default_source = _default_name("source")
    default_sink = _default_name("sink")
    raw_sources = _pactl_json("sources")
    sources: list[AudioSource] = []
    monitor_by_sink_index: dict[str, str] = {}
    for item in raw_sources:
        monitor = item.get("monitor_of_sink")
        if monitor in ("4294967295", 4294967295, None):
            monitor = None
        source_name = str(item.get("name", ""))
        if monitor is not None:
            monitor_by_sink_index[str(monitor)] = source_name
        sources.append(AudioSource(
            index=str(item.get("index", "")),
            name=source_name,
            description=str(item.get("description", "")),
            state=str(item.get("state", "unknown")),
            sample_spec=str(item.get("sample_specification", item.get("sample_spec", ""))),
            channel_map=str(item.get("channel_map", "")),
            monitor_of_sink=str(monitor) if monitor is not None else None,
            properties=dict(item.get("properties") or {}),
            default=str(item.get("name", "")) == default_source,
        ))
    sinks: list[AudioSink] = []
    for item in _pactl_json("sinks"):
        sink_index = str(item.get("index", ""))
        monitor_source = item.get("monitor_source_name") or monitor_by_sink_index.get(sink_index)
        raw_monitor = item.get("monitor_source")
        if not monitor_source and isinstance(raw_monitor, str) and not raw_monitor.isdigit():
            monitor_source = raw_monitor
        sinks.append(AudioSink(
            index=sink_index,
            name=str(item.get("name", "")),
            description=str(item.get("description", "")),
            state=str(item.get("state", "unknown")),
            sample_spec=str(item.get("sample_specification", item.get("sample_spec", ""))),
            channel_map=str(item.get("channel_map", "")),
            monitor_source=monitor_source,
            properties=dict(item.get("properties") or {}),
            default=str(item.get("name", "")) == default_sink,
        ))
    return {
        "default_source": default_source,
        "default_sink": default_sink,
        "sources": [asdict(value) | {"kind": value.kind} for value in sources],
        "sinks": [asdict(value) for value in sinks],
    }



def list_client_streams() -> dict[str, list[dict[str, Any]]]:
    """Liste les streams clients ouverts côté capture et playback.

    PulseAudio appelle ces objets source-outputs (clients lisant une source) et
    sink-inputs (clients écrivant dans une sortie). PipeWire-Pulse maintient ces
    vues et elles permettent de distinguer l'activité d'une application de celle
    créée par l'ouverture d'un périphérique par Ambient lui-même.
    """
    return {
        "source_outputs": _pactl_json("source-outputs"),
        "sink_inputs": _pactl_json("sink-inputs"),
    }

def format_audio_inventory(inventory: dict[str, Any]) -> str:
    lines = [f"Source par défaut : {inventory.get('default_source')}", f"Sortie par défaut : {inventory.get('default_sink')}", ""]
    lines.append("Sources capturables :")
    for item in inventory["sources"]:
        marker = "*" if item["default"] else " "
        lines.append(f" {marker} [{item['kind']:<14}] {item['name']}")
        lines.append(f"     {item['description']} — {item['state']} — {item['sample_spec']}")
    lines.append("")
    lines.append("Sorties :")
    for item in inventory["sinks"]:
        marker = "*" if item["default"] else " "
        lines.append(f" {marker} {item['name']}")
        lines.append(f"     {item['description']} — monitor={item.get('monitor_source')}")
    return "\n".join(lines)


def choose_default_source(kind: str, inventory: dict[str, Any] | None = None) -> str:
    inventory = inventory or list_audio()
    if kind == "microphone":
        candidates = [item for item in inventory["sources"] if item["kind"] == "microphone"]
        selected = next((item for item in candidates if item["default"]), None)
        if not selected and candidates:
            selected = candidates[0]
    elif kind == "system-monitor":
        default_sink = inventory.get("default_sink")
        selected = None
        for sink in inventory["sinks"]:
            if sink["name"] == default_sink and sink.get("monitor_source"):
                name = sink["monitor_source"]
                selected = next((item for item in inventory["sources"] if item["name"] == name), None)
                if selected:
                    break
        if not selected:
            selected = next((item for item in inventory["sources"] if item["kind"] == "system-monitor"), None)
    else:
        raise ValueError(f"Type de source inconnu: {kind}")
    if not selected:
        raise RuntimeError(f"Aucune source disponible pour {kind}")
    return str(selected["name"])


def analyze_wav(path: Path, silence_rms_threshold: float = 120.0) -> AudioMetrics:
    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.getnframes()
        raw = wav.readframes(frames)
    if sample_width != 2:
        raise ValueError(f"Analyse limitée au PCM 16 bits, reçu {sample_width * 8} bits")
    samples = array.array("h")
    samples.frombytes(raw)
    if os.sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        rms = 0.0
        peak = 0
    else:
        squares = sum(value * value for value in samples)
        rms = math.sqrt(squares / len(samples))
        peak = max(abs(value) for value in samples)
    peak_dbfs = None if peak == 0 else 20 * math.log10(peak / 32767)
    duration = frames / rate if rate else 0.0
    return AudioMetrics(
        duration_seconds=round(duration, 3),
        sample_rate=rate,
        channels=channels,
        sample_width_bytes=sample_width,
        frames=frames,
        rms=round(rms, 2),
        peak=peak,
        peak_dbfs=round(peak_dbfs, 2) if peak_dbfs is not None else None,
        likely_silent=rms < silence_rms_threshold,
    )


def _capture_command(source: str, output: Path, duration: float, cfg: AudioConfig, backend: str) -> list[str]:
    if backend == "ffmpeg-pulse":
        return [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "warning", "-y",
            "-f", "pulse", "-i", source,
            "-t", str(duration),
            "-ac", str(cfg.channels), "-ar", str(cfg.sample_rate),
            "-c:a", "pcm_s16le", str(output),
        ]
    if backend == "pw-record":
        return [
            "pw-record", "--target", source,
            "--rate", str(cfg.sample_rate), "--channels", str(cfg.channels),
            "--format", "s16", str(output),
        ]
    raise ValueError(f"Backend inconnu: {backend}")


def capture_source(
    source: str,
    output: Path,
    duration: float,
    cfg: AudioConfig,
    *,
    backend: str = "auto",
    delete_after: bool = False,
) -> CaptureResult:
    if duration <= 0 or duration > 300:
        raise ValueError("La durée doit être comprise entre 0 et 300 secondes")
    ensure_parent(output)
    selected_backend = backend
    if selected_backend == "auto":
        selected_backend = "ffmpeg-pulse" if which("ffmpeg") else "pw-record"
    command = _capture_command(source, output, duration, cfg, selected_backend)
    stderr = ""
    returncode = 0
    if selected_backend == "ffmpeg-pulse":
        proc = run(command, timeout=duration + 20, check=False)
        returncode = proc.returncode
        stderr = (proc.stderr or "").strip()
    else:
        proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            _, stderr = proc.communicate(timeout=duration)
        except subprocess.TimeoutExpired:
            proc.send_signal(signal.SIGINT)
            try:
                _, stderr = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                _, stderr = proc.communicate()
        returncode = proc.returncode or 0
        # pw-record est interrompu volontairement à la fin de la durée.
        if returncode in (-signal.SIGINT, 130):
            returncode = 0
    metrics = analyze_wav(output, cfg.silence_rms_threshold) if output.is_file() and output.stat().st_size > 44 else None
    deleted = False
    if delete_after and output.exists():
        output.unlink()
        deleted = True
    if returncode != 0:
        raise CommandError(command, returncode, stderr)
    return CaptureResult(
        source=source,
        output=str(output),
        backend=selected_backend,
        command=command,
        returncode=returncode,
        stderr=stderr,
        metrics=metrics,
        deleted=deleted,
    )


def dual_capture(
    microphone: str,
    system_monitor: str,
    duration: float,
    cfg: AudioConfig,
    output_dir: Path,
    *,
    delete_after: bool = False,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, CaptureResult] = {}
    errors: dict[str, str] = {}

    def worker(label: str, source: str, filename: str) -> None:
        try:
            results[label] = capture_source(
                source,
                output_dir / filename,
                duration,
                cfg,
                delete_after=delete_after,
            )
        except Exception as exc:  # rapporter les deux côtés, même si un seul échoue
            errors[label] = str(exc)

    threads = [
        threading.Thread(target=worker, args=("microphone", microphone, "microphone.wav"), daemon=True),
        threading.Thread(target=worker, args=("system_monitor", system_monitor, "system-monitor.wav"), daemon=True),
    ]
    started = time.time()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(duration + 30)
    return {
        "ok": not errors and len(results) == 2,
        "duration_requested": duration,
        "elapsed_seconds": round(time.time() - started, 3),
        "results": {key: asdict(value) for key, value in results.items()},
        "errors": errors,
    }


def temporary_capture_path(name: str = "capture.wav") -> tuple[object, Path]:
    holder = secure_temp_dir(prefix="capture-")
    return holder, Path(holder.name) / name
