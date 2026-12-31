"""Worker persistant CrispASR via le mode serveur HTTP (#77).

Lance `crispasr --server` en **loopback 127.0.0.1 uniquement** (jamais
d'exposition externe), charge le modèle une seule fois et le garde en mémoire
entre les extraits. Le serveur est arrêté après inactivité et relancé si
crash. Les inférences passent par l'API OpenAI-compatible
`POST /v1/audio/transcriptions`.

Activation explicite : `Settings.crisp_server = true`. Par défaut, le
comportement one-shot (processus par extrait) est conservé pour comparaison
(#77).
"""

import subprocess as sp
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import httpx

from .store import root

HOST = "127.0.0.1"  # loopback uniquement, jamais 0.0.0.0
PORT = 8077  # port loopback dédié à Ambient
IDLE_STOP_S = 300.0  # arrêt du serveur après 5 min d'inactivité
START_TIMEOUT_S = 60.0
REQUEST_TIMEOUT_S = 180.0

_lock = threading.RLock()  # RLock : start() appelle stop() sous le même lock
_proc: sp.Popen | None = None
_profile: str | None = None
_last_used = 0.0


def _model_filename(profile: str) -> str:
    return profile + ".bin" if profile in ("small", "turbo") else profile + ".gguf"


def _base_url() -> str:
    return f"http://{HOST}:{PORT}"


def _running() -> bool:
    return _proc is not None and _proc.poll() is None


def start(profile: str, threads: int = 2) -> None:
    """Lance le serveur CrispASR pour le profil si pas déjà actif."""
    global _proc, _profile, _last_used
    with _lock:
        if _running() and _profile == profile:
            _last_used = time.monotonic()
            return
        if _running():
            stop()
        m = root() / "models"
        cmd = [
            str(m / "crispasr"),
            "--server",
            "--host",
            HOST,
            "--port",
            str(PORT),
            "-m",
            str(m / _model_filename(profile)),
            "-t",
            str(threads),
        ]
        _proc = sp.Popen(cmd, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        _profile = profile
        _last_used = time.monotonic()
    _wait_ready()


def _wait_ready(timeout: float = START_TIMEOUT_S) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _proc is not None and _proc.poll() is not None:
            raise RuntimeError("CrispASR server exited during startup")
        try:
            with urllib.request.urlopen(_base_url() + "/v1/models", timeout=2) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.3)
    raise TimeoutError("CrispASR server not ready")


def transcribe(wav_path: Path, profile: str, threads: int = 2) -> dict:
    """Transcrit un WAV via le serveur persistant. Retourne le JSON verbose."""
    global _last_used
    start(profile, threads)
    with _lock:
        _last_used = time.monotonic()
    with open(wav_path, "rb") as f:
        r = httpx.post(
            _base_url() + "/v1/audio/transcriptions",
            files={"file": (wav_path.name, f, "audio/wav")},
            data={
                "model": profile,
                "language": "fr",
                "response_format": "verbose_json",
                "word_timestamps": "true",
            },
            timeout=REQUEST_TIMEOUT_S,
        )
        r.raise_for_status()
        return r.json()


def stop() -> None:
    """Arrête immédiatement le serveur (annulation, retour arrière)."""
    global _proc, _profile
    with _lock:
        if _proc is not None:
            _proc.terminate()
            try:
                _proc.wait(timeout=10)
            except sp.TimeoutExpired:
                _proc.kill()
            _proc = None
        _profile = None


def stop_if_idle(now: float | None = None) -> bool:
    """Arrête le serveur s'il est inactif depuis IDLE_STOP_S.

    Retourne True si un arrêt a eu lieu. Thread-safe.
    """
    global _last_used
    with _lock:
        if not _running():
            return False
        reference = time.monotonic() if now is None else now
        if reference - _last_used <= IDLE_STOP_S:
            return False
        stop()
        return True
