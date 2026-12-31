"""Worker persistant CrispASR via le mode serveur HTTP (#77, durci #107).

Lance `crispasr --server` en **loopback 127.0.0.1 uniquement** (jamais
d'exposition externe), sur un **port dynamique** avec un **jeton secret**
(transmis au serveur via CRISPASR_API_KEYS et exigé côté client). Le modèle
est chargé une seule fois et gardé en mémoire entre les extraits. Le serveur
est enveloppé de **prlimit/nice**, arrêté après inactivité et relancé si
crash. Les proxies d'environnement HTTP sont **désactivés** (trust_env=False).

Activation explicite : `Settings.crisp_server = true`. Par défaut, le
comportement one-shot (processus par extrait) est conservé pour comparaison
(#77).

Les réservations du serveur participent au budget global de `resources.py`.
La validation RSS/CPU et l'annulation native sur le poste cible restent
suivies dans #89.
"""

import os
import secrets
import socket
import subprocess as sp
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import httpx

from . import resources
from .store import root

HOST = "127.0.0.1"  # loopback uniquement, jamais 0.0.0.0
IDLE_STOP_S = 300.0  # arrêt du serveur après 5 min d'inactivité
START_TIMEOUT_S = 60.0
REQUEST_TIMEOUT_S = 60.0  # borné pour une annulation réactive (#107)

_lock = threading.RLock()  # RLock : start() appelle stop() sous le même lock
_proc: sp.Popen | None = None
_profile: str | None = None
_port: int | None = None
_token: str | None = None
_last_used = 0.0
_reservation: resources.Reservation | None = None


def _model_filename(profile: str) -> str:
    return profile + ".bin" if profile in ("small", "turbo") else profile + ".gguf"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _base_url() -> str:
    return f"http://{HOST}:{_port}"


def _headers() -> dict:
    return {"Authorization": f"Bearer {_token}"} if _token else {}


def _running() -> bool:
    return _proc is not None and _proc.poll() is None


def start(profile: str, threads: int = 2) -> None:
    """Lance le serveur CrispASR pour le profil si pas déjà actif."""
    global _proc, _profile, _port, _token, _last_used, _reservation
    with _lock:
        if _running() and _profile == profile:
            _last_used = time.monotonic()
            return
        if _proc is not None:
            stop()
        _port = _free_port()
        _token = secrets.token_urlsafe(32)
        m = root() / "models"
        cmd = [
            "prlimit",
            f"--as={resources.PERSISTENT_AS_BYTES}",
            "--cpu=300",
            "--",
            "nice",
            "-n",
            "10",
            "--",
            str(m / "crispasr"),
            "--server",
            "--host",
            HOST,
            "--port",
            str(_port),
            "-m",
            str(m / _model_filename(profile)),
            "-t",
            str(threads),
        ]
        env = dict(os.environ, CRISPASR_API_KEYS=_token)
        reservation = resources.acquire(profile, resources.PERSISTENT_AS_BYTES)
        if reservation is None:
            raise resources.ResourceBusy("RESOURCE_BUDGET")
        try:
            _proc = sp.Popen(cmd, stdout=sp.DEVNULL, stderr=sp.DEVNULL, env=env)
        except Exception:
            resources.release(reservation)
            raise
        resources.attach(reservation, _proc)
        _reservation = reservation
        _profile = profile
        _last_used = time.monotonic()
    _wait_ready()


def _wait_ready(timeout: float = START_TIMEOUT_S) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _proc is not None and _proc.poll() is not None:
            raise RuntimeError("CrispASR server exited during startup")
        try:
            req = urllib.request.Request(_base_url() + "/v1/models", headers=_headers())
            with urllib.request.urlopen(req, timeout=2) as r:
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
    # trust_env=False : ignore les proxies d'environnement (#107).
    with httpx.Client(trust_env=False, timeout=REQUEST_TIMEOUT_S) as client:
        with open(wav_path, "rb") as f:
            r = client.post(
                _base_url() + "/v1/audio/transcriptions",
                files={"file": (wav_path.name, f, "audio/wav")},
                data={
                    "model": profile,
                    "language": "fr",
                    "response_format": "verbose_json",
                    "word_timestamps": "true",
                },
                headers=_headers(),
            )
        r.raise_for_status()
        return r.json()


def stop() -> None:
    """Arrête immédiatement le serveur (annulation, retour arrière)."""
    global _proc, _profile, _port, _token, _reservation
    with _lock:
        if _proc is not None:
            _proc.terminate()
            try:
                _proc.wait(timeout=10)
            except sp.TimeoutExpired:
                _proc.kill()
                _proc.wait(timeout=5)
            _proc = None
        resources.release(_reservation)
        _reservation = None
        _profile = None
        _port = None
        _token = None


def stop_if_idle(now: float | None = None) -> bool:
    """Arrête le serveur s'il est inactif depuis IDLE_STOP_S.

    Retourne True si un arrêt a eu lieu. Thread-safe.
    """
    with _lock:
        if not _running():
            return False
        reference = time.monotonic() if now is None else now
        if reference - _last_used <= IDLE_STOP_S:
            return False
        stop()
        return True
