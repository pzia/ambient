"""Worker Parakeet dédié (#107) : isolement du runtime natif sherpa-onnx.

Processus séparé lancé par ``ambient.parakeet`` : un crash natif de
sherpa-onnx ne peut ni arrêter le core ni la capture. Le recognizer est
chargé une seule fois et gardé en mémoire entre les extraits.

IPC : messages JSON UTF-8 framés sur stdin/stdout (4 octets de longueur
big-endian + payload), taille bornée (MAX_MESSAGE), version de schéma ``v``.
Les messages d'erreur ne propagent jamais ``str(exc)`` (chemins privés).
"""

import array
import base64
import json
import struct
import sys

MAX_MESSAGE = 16 * 1024 * 1024  # borne des messages IPC
PROTOCOL_VERSION = 1
SAMPLE_RATE = 16000

_recognizer = None


def _read_exact(n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sys.stdin.buffer.read(n - len(data))
        if not chunk:
            return b""
        data += chunk
    return data


def _read_message() -> dict | None:
    header = _read_exact(4)
    if not header:
        return None  # EOF : le parent a fermé le pipe
    (length,) = struct.unpack(">I", header)
    if length > MAX_MESSAGE:
        raise ValueError("IPC message too large")
    payload = _read_exact(length)
    if len(payload) < length:
        return None
    return json.loads(payload)


def _send_message(msg: dict) -> None:
    payload = json.dumps(msg).encode()
    sys.stdout.buffer.write(struct.pack(">I", len(payload)) + payload)
    sys.stdout.buffer.flush()


def _load_recognizer(threads: int):
    global _recognizer
    if _recognizer is not None:
        return _recognizer
    import sherpa_onnx  # type: ignore[import-not-found]

    from .store import root

    d = root() / "models" / "parakeet"
    _recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(d / "encoder.int8.onnx"),
        decoder=str(d / "decoder.int8.onnx"),
        joiner=str(d / "joiner.int8.onnx"),
        tokens=str(d / "tokens.txt"),
        num_threads=threads,
        debug=False,
    )
    return _recognizer


def _transcribe(pcm_b64: str, threads: int) -> str:
    rec = _load_recognizer(threads)
    pcm = base64.b64decode(pcm_b64)
    samples = array.array("h")
    samples.frombytes(pcm)
    waveform = [s / 32768.0 for s in samples]
    stream = rec.create_stream()
    stream.accept_waveform(SAMPLE_RATE, waveform)
    rec.decode_stream(stream)
    return stream.result.text


def main() -> None:
    global _recognizer
    while True:
        try:
            msg = _read_message()
        except (ValueError, json.JSONDecodeError) as exc:
            _send_message(
                {
                    "v": PROTOCOL_VERSION,
                    "type": "error",
                    "code": "IPC.PROTOCOL",
                    "kind": type(exc).__name__,
                }
            )
            continue
        if msg is None:
            return
        try:
            kind = msg.get("type")
            if kind == "ping":
                _send_message({"v": PROTOCOL_VERSION, "type": "pong"})
            elif kind == "transcribe":
                text = _transcribe(msg["pcm"], int(msg.get("threads", 2)))
                _send_message(
                    {
                        "v": PROTOCOL_VERSION,
                        "type": "result",
                        "id": msg.get("id"),
                        "text": text,
                    }
                )
            elif kind == "unload":
                _recognizer = None
                _send_message({"v": PROTOCOL_VERSION, "type": "ok"})
            else:
                _send_message(
                    {
                        "v": PROTOCOL_VERSION,
                        "type": "error",
                        "code": "IPC.UNKNOWN",
                        "id": msg.get("id"),
                    }
                )
        except Exception as exc:
            # Ne jamais propager str(exc) : il peut contenir des chemins.
            _send_message(
                {
                    "v": PROTOCOL_VERSION,
                    "type": "error",
                    "code": "WORKER.ERROR",
                    "id": msg.get("id"),
                    "kind": type(exc).__name__,
                }
            )


if __name__ == "__main__":
    main()
