"""Adaptateur Parakeet TDT 0.6B v3 via un worker dédié (#87, isolement #107).

Le runtime natif sherpa-onnx est chargé dans un **processus séparé**
(`python -m ambient.parakeet_worker`) : un crash natif ne peut pas arrêter le
core ni la capture. Le worker est persistant (recognizer chargé une fois),
enveloppé de prlimit/nice, lancé dans sa propre session (groupe de processus
tuable), et arrêté après inactivité. IPC JSON framé, borné et versionné sur
stdin/stdout, avec timeout de réponse borné.

Installation (sur activation explicite, TinyASR reste le défaut) :
- `pip install sherpa-onnx` dans le venv Ambient
- Modèle INT8 `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` placé dans
  `<XDG_DATA_HOME>/ambient/models/parakeet/` (encoder.int8.onnx,
  decoder.int8.onnx, joiner.int8.onnx, tokens.txt)

Licence du modèle : CC-BY-4.0 (NVIDIA). Aucun audio n'est envoyé à l'extérieur.
"""

import base64
import importlib.util
import json
import os
import select
import signal
import struct
import subprocess as sp
import sys
import threading
import time
from pathlib import Path

import ambient

from . import resources
from .store import root

IDLE_UNLOAD_S = 300.0  # arrêt du worker après 5 min d'inactivité
SAMPLE_RATE = 16000
MAX_MESSAGE = 16 * 1024 * 1024  # borne des messages IPC
PROTOCOL_VERSION = 1
REQUEST_TIMEOUT_S = 180.0  # borné pour une annulation réactive
STOP_TIMEOUT_S = 10.0

_lock = threading.RLock()
_proc: sp.Popen | None = None
_last_used = 0.0
_request_id = 0
_reservation: resources.Reservation | None = None


def model_dir():
    return root() / "models" / "parakeet"


def available() -> bool:
    """Le modèle INT8 est présent et sherpa_onnx est installable.

    ``find_spec`` localise le package sans l'importer : le runtime natif
    n'est jamais chargé dans le processus core.
    """
    d = model_dir()
    required = (
        "encoder.int8.onnx",
        "decoder.int8.onnx",
        "joiner.int8.onnx",
        "tokens.txt",
    )
    if not all((d / name).is_file() for name in required):
        return False
    return importlib.util.find_spec("sherpa_onnx") is not None


def _read_exact(stream, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = stream.read(n - len(data))
        if not chunk:
            raise EOFError("Parakeet worker stdout closed")
        data += chunk
    return data


def _stop_locked() -> None:
    """Tue le groupe de processus du worker (session dédiée)."""
    global _proc, _reservation
    proc = _proc
    if proc is None:
        resources.release(_reservation)
        _reservation = None
        return
    try:
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
            try:
                proc.wait(timeout=STOP_TIMEOUT_S)
            except sp.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                proc.wait(timeout=5)
    except OSError:
        pass
    if proc.poll() is not None:
        _proc = None
        resources.release(_reservation)
        _reservation = None


def _ensure_running() -> sp.Popen:
    """Lance le worker dédié si nécessaire et retourne le processus."""
    global _proc, _last_used, _reservation
    if _proc is not None and _proc.poll() is None:
        _last_used = time.monotonic()
        return _proc
    _stop_locked()
    if _proc is not None:
        raise RuntimeError("PARAKEET.STOP_FAILED")
    pkg_root = str(Path(ambient.__file__).resolve().parent.parent)
    existing = os.environ.get("PYTHONPATH", "")
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_root + (os.pathsep + existing if existing else "")
    cmd = [
        "prlimit",
        f"--as={resources.PERSISTENT_AS_BYTES}",
        "--cpu=300",
        "--",
        "nice",
        "-n",
        "10",
        "--",
        sys.executable,
        "-m",
        "ambient.parakeet_worker",
    ]
    reservation = resources.acquire("parakeet", resources.PERSISTENT_AS_BYTES)
    if reservation is None:
        raise resources.ResourceBusy("RESOURCE_BUDGET")
    try:
        _proc = sp.Popen(
            cmd,
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            env=env,
            bufsize=0,  # non bufferisé : poll() fiable sur stdout
            start_new_session=True,  # groupe de processus dédié tuable
        )
    except Exception:
        resources.release(reservation)
        raise
    resources.attach(reservation, _proc)
    _reservation = reservation
    _last_used = time.monotonic()
    return _proc


def _request(msg: dict) -> dict:
    """Envoie une requête au worker et attend la réponse bornée."""
    global _last_used
    with _lock:
        proc = _ensure_running()
        assert proc.stdin is not None and proc.stdout is not None
        payload = json.dumps(msg).encode()
        if len(payload) > MAX_MESSAGE:
            raise ValueError("IPC message too large")
        try:
            proc.stdin.write(struct.pack(">I", len(payload)) + payload)
            proc.stdin.flush()
            # poll() et non select() : select() échoue au-delà de 1024
            # descripteurs (FD_SETSIZE), fréquent dans les runners CI.
            poller = select.poll()
            poller.register(proc.stdout.fileno(), select.POLLIN)
            if not poller.poll(REQUEST_TIMEOUT_S * 1000):
                raise TimeoutError("PARAKEET.RESPONSE_TIMEOUT")
            header = _read_exact(proc.stdout, 4)
            (length,) = struct.unpack(">I", header)
            if length > MAX_MESSAGE:
                raise ValueError("IPC message too large")
            response = json.loads(_read_exact(proc.stdout, length))
        except (EOFError, BrokenPipeError, OSError) as exc:
            # Le worker a crashé (crash natif) : on le nettoie, l'appelant
            # pourra relancer. Le core et la capture survivent (#107).
            _stop_locked()
            raise RuntimeError(
                "PARAKEET.WORKER_CRASH:" + type(exc).__name__
            ) from None
        _last_used = time.monotonic()
        return response


def transcribe(pcm: bytes, threads: int = 2) -> str:
    """Transcrit du PCM 16 kHz mono s16le via le worker dédié."""
    global _request_id
    with _lock:
        _request_id += 1
        msg_id = _request_id
    response = _request(
        {
            "v": PROTOCOL_VERSION,
            "type": "transcribe",
            "id": msg_id,
            "pcm": base64.b64encode(pcm).decode(),
            "threads": threads,
        }
    )
    if response.get("type") == "error":
        raise RuntimeError("PARAKEET." + str(response.get("code", "UNKNOWN")))
    if response.get("id") != msg_id or response.get("type") != "result":
        raise RuntimeError("PARAKEET.IPC_MISMATCH")
    return response.get("text", "")


def unload() -> None:
    """Arrête immédiatement le worker (annulation, retour arrière)."""
    with _lock:
        _stop_locked()


def unload_if_idle(now: float | None = None) -> bool:
    """Arrête le worker s'il est inactif depuis IDLE_UNLOAD_S.

    Retourne True si un arrêt a eu lieu. Thread-safe.
    """
    with _lock:
        if _proc is None or _proc.poll() is not None:
            return False
        reference = time.monotonic() if now is None else now
        if reference - _last_used <= IDLE_UNLOAD_S:
            return False
        _stop_locked()
        return True
