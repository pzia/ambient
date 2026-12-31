"""Adaptateur Parakeet TDT 0.6B v3 via sherpa-onnx (#87).

Runtime CPU local : l'API Python sherpa_onnx charge le recognizer **une seule
fois** et le garde en mémoire entre deux extraits (worker persistant), sans
rechargement à chaque transcription. Le recognizer est déchargé après une
période d'inactivité pour libérer la RAM (~600 Mo en INT8).

Installation (sur activation explicite, TinyASR reste le défaut) :
- `pip install sherpa-onnx` dans le venv Ambient
- Modèle INT8 `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` placé dans
  `<XDG_DATA_HOME>/ambient/models/parakeet/` (encoder.int8.onnx,
  decoder.int8.onnx, joiner.int8.onnx, tokens.txt)

Licence du modèle : CC-BY-4.0 (NVIDIA). Aucun audio n'est envoyé à l'extérieur.
"""

import array
import threading
import time

from .store import root

IDLE_UNLOAD_S = 300.0  # déchargement du recognizer après 5 min d'inactivité
SAMPLE_RATE = 16000

_lock = threading.Lock()
_recognizer = None
_last_used = 0.0


def model_dir():
    return root() / "models" / "parakeet"


def available() -> bool:
    """Le modèle INT8 est présent et sherpa_onnx est importable."""
    d = model_dir()
    required = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
    if not all((d / name).is_file() for name in required):
        return False
    try:
        import sherpa_onnx  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        return False
    return True


def _load():
    """Charge le recognizer une seule fois (worker persistant)."""
    global _recognizer, _last_used
    if _recognizer is not None:
        _last_used = time.monotonic()
        return _recognizer
    import sherpa_onnx  # type: ignore[import-not-found]

    d = model_dir()
    _recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(d / "encoder.int8.onnx"),
        decoder=str(d / "decoder.int8.onnx"),
        joiner=str(d / "joiner.int8.onnx"),
        tokens=str(d / "tokens.txt"),
        num_threads=2,
        debug=False,
    )
    _last_used = time.monotonic()
    return _recognizer


def unload_if_idle(now: float | None = None) -> bool:
    """Décharge le recognizer s'il est inactif depuis IDLE_UNLOAD_S.

    Retourne True si un déchargement a eu lieu. Thread-safe.
    """
    global _recognizer
    with _lock:
        if _recognizer is None:
            return False
        reference = time.monotonic() if now is None else now
        if reference - _last_used <= IDLE_UNLOAD_S:
            return False
        _recognizer = None
        return True


def unload() -> None:
    """Décharge immédiatement le recognizer (annulation, retour arrière)."""
    global _recognizer
    with _lock:
        _recognizer = None


def transcribe(pcm: bytes, threads: int = 2) -> str:
    """Transcrit du PCM 16 kHz mono s16le avec le recognizer persistant."""
    global _last_used
    samples = array.array("h")
    samples.frombytes(pcm)
    waveform = [s / 32768.0 for s in samples]
    with _lock:
        rec = _load()
        _last_used = time.monotonic()
        stream = rec.create_stream()
        stream.accept_waveform(SAMPLE_RATE, waveform)
        rec.decode_stream(stream)
        return stream.result.text
