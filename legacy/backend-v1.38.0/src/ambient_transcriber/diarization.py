from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Protocol

from .config import AppConfig
from .providers import ProviderError


class DiarizationBackend(Protocol):
    backend_id: str

    def ready(self) -> bool: ...
    def diarize(self, audio_path: Path) -> list[dict[str, Any]]: ...
    def snapshot(self) -> dict[str, Any]: ...
    def engine_name(self) -> str: ...


def normalized_diarization_backend_id(value: str | None) -> str:
    backend = str(value or "off").strip().lower()
    if backend in {"", "off", "none", "disabled"}:
        return "off"
    if backend == "sherpa_onnx":
        return "sherpa_onnx"
    return backend


class DisabledDiarizationBackend:
    backend_id = "off"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def ready(self) -> bool:
        return True

    def diarize(self, audio_path: Path) -> list[dict[str, Any]]:
        return []

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.backend_id,
            "kind": "disabled",
            "selected": normalized_diarization_backend_id(self.cfg.speaker.diarization.backend) == self.backend_id,
            "configured": True,
            "available": True,
            "ready": True,
            "capabilities": {"offline": True, "speaker_intervals": False, "confidence": False},
        }

    def engine_name(self) -> str:
        return "off"


_SHERPA_SEGMENT_RE = re.compile(
    r"^\s*(?P<start>\d+(?:\.\d+)?)\s+--\s+(?P<end>\d+(?:\.\d+)?)\s+speaker_(?P<speaker>\d+)"
    r"(?:\s+confidence=(?P<confidence>[-+]?\d+(?:\.\d+)?))?\s*$"
)


def parse_sherpa_onnx_output(stdout: str) -> list[dict[str, Any]]:
    """Parse the stable CLI segment lines while ignoring config/progress chatter."""
    rows: list[dict[str, Any]] = []
    for raw in str(stdout or "").splitlines():
        match = _SHERPA_SEGMENT_RE.match(raw)
        if not match:
            continue
        speaker_index = int(match.group("speaker"))
        row: dict[str, Any] = {
            "start": float(match.group("start")),
            "end": float(match.group("end")),
            # sherpa IDs are zero based; Ambient labels speakers in order of appearance.
            "speaker": f"S{speaker_index + 1:02d}",
        }
        if match.group("confidence") is not None:
            row["confidence"] = float(match.group("confidence"))
        rows.append(row)
    return rows


class SherpaOnnxDiarizationBackend:
    backend_id = "sherpa_onnx"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.local = cfg.speaker.diarization.sherpa_onnx
        self._last_error: str | None = None
        self._last_success_at: str | None = None
        self._last_duration_ms: int | None = None

    def _binary(self) -> str | None:
        configured = str(self.local.binary or "").strip()
        if not configured:
            configured = "sherpa-onnx-offline-speaker-diarization"
        if "/" in configured:
            path = Path(configured).expanduser()
            return str(path) if path.is_file() else None
        return shutil.which(configured)

    def _segmentation_model(self) -> Path:
        return Path(str(self.local.segmentation_model or "")).expanduser()

    def _embedding_model(self) -> Path:
        return Path(str(self.local.embedding_model or "")).expanduser()

    def _configuration_error(self) -> str | None:
        if not self._binary():
            return "Binaire sherpa-onnx-offline-speaker-diarization introuvable"
        if not self._segmentation_model().is_file():
            return "Modèle ONNX de segmentation speaker introuvable"
        if not self._embedding_model().is_file():
            return "Modèle ONNX d'embedding speaker introuvable"
        return None

    def ready(self) -> bool:
        error = self._configuration_error()
        self._last_error = error
        return error is None

    def diarize(self, audio_path: Path) -> list[dict[str, Any]]:
        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)
        error = self._configuration_error()
        if error:
            self._last_error = error
            raise ProviderError(error, kind="configuration")
        binary = self._binary()
        assert binary is not None
        command = [
            binary,
            f"--segmentation.pyannote-model={self._segmentation_model()}",
            f"--embedding.model={self._embedding_model()}",
        ]
        num_clusters = int(self.local.num_clusters or 0)
        if num_clusters > 0:
            command.append(f"--clustering.num-clusters={num_clusters}")
        else:
            command.append(f"--clustering.cluster-threshold={float(self.local.cluster_threshold):.6g}")
        command.append(str(audio_path))
        started = time.monotonic()
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=max(1, int(self.local.timeout_seconds)),
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self._last_error = str(exc)
            raise ProviderError(f"Échec sherpa-onnx: {exc}", kind="server") from exc
        self._last_duration_ms = max(0, round((time.monotonic() - started) * 1000))
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[-2000:]
            self._last_error = message
            raise ProviderError(f"sherpa-onnx a échoué: {message}", kind="server")
        rows = parse_sherpa_onnx_output(proc.stdout)
        if not rows:
            self._last_error = "sherpa-onnx n'a retourné aucun intervalle speaker"
            raise ProviderError(self._last_error, kind="server")
        self._last_error = None
        self._last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return rows

    def snapshot(self) -> dict[str, Any]:
        binary = self._binary()
        segmentation = self._segmentation_model()
        embedding = self._embedding_model()
        configured = bool(binary and segmentation.is_file() and embedding.is_file())
        return {
            "id": self.backend_id,
            "kind": "local_binary",
            "runtime": "sherpa-onnx",
            "selected": normalized_diarization_backend_id(self.cfg.speaker.diarization.backend) == self.backend_id,
            "configured": configured,
            "available": bool(binary),
            "ready": configured,
            "binary": binary,
            "segmentation_model": str(segmentation) if str(self.local.segmentation_model or "").strip() else None,
            "embedding_model": str(embedding) if str(self.local.embedding_model or "").strip() else None,
            "num_clusters": int(self.local.num_clusters or 0),
            "cluster_threshold": float(self.local.cluster_threshold),
            "required": bool(self.cfg.speaker.diarization.required),
            "last_error": self._last_error,
            "last_success_at": self._last_success_at,
            "last_duration_ms": self._last_duration_ms,
            "capabilities": {"offline": True, "speaker_intervals": True, "confidence": False},
        }

    def engine_name(self) -> str:
        return "sherpa-onnx"


def _overlap(start: float, end: float, ds: float, de: float) -> float:
    return max(0.0, min(end, de) - max(start, ds))


def _speaker_for_interval(start: float, end: float, diarization: list[dict[str, Any]]) -> str | None:
    best_speaker: str | None = None
    best_overlap = 0.0
    midpoint = start + max(0.0, end - start) / 2.0
    for row in diarization:
        try:
            ds = float(row.get("start") or 0.0)
            de = float(row.get("end") or ds)
        except (TypeError, ValueError):
            continue
        speaker = str(row.get("speaker") or "").strip()
        if not speaker:
            continue
        overlap = _overlap(start, end, ds, de)
        if overlap > best_overlap:
            best_overlap = overlap
            best_speaker = speaker
        elif best_speaker is None and ds <= midpoint <= de:
            best_speaker = speaker
    return best_speaker


def _join_words(words: list[dict[str, Any]]) -> str:
    """Rebuild readable text from backend word tokens.

    Whisper-style tokens often carry their leading whitespace while Vosk words
    are normally bare lexical items. Preserve explicit token whitespace when it
    exists and insert a separator only when neither side provides one.
    """
    text = ""
    no_space_before = frozenset(",.;:!?%)]}»")
    for word in words:
        token = str(word.get("word") or "")
        if not token.strip():
            continue
        if not text:
            text = token.strip()
            continue
        stripped = token.strip()
        if token[:1].isspace() or text[-1:].isspace() or stripped[:1] in no_space_before:
            text += token
        else:
            text += " " + stripped
    return re.sub(r"\s+", " ", text).strip()


def apply_diarization_to_payload(payload: dict[str, Any], diarization: list[dict[str, Any]]) -> dict[str, Any]:
    """Use diarization primarily as a turn-boundary detector.

    When the STT already provides a speaker label, that label is preserved as a
    weak provider prior/provenance value. External diarization may still split a
    segment at word boundaries; the external speaker is exposed as
    ``diarization_speaker`` but does not replace the native STT label. Without a
    native label, the diarizer speaker becomes the raw speaker prior.
    """
    result = dict(payload)
    segments = [dict(x) for x in (payload.get("segments") or []) if isinstance(x, dict)]
    if not segments or not diarization:
        return result

    native_present = any(str(seg.get("speaker") or "").strip() for seg in segments)
    out: list[dict[str, Any]] = []
    for seg in segments:
        try:
            seg_start = float(seg.get("start") or 0.0)
            seg_end = float(seg.get("end") or seg_start)
        except (TypeError, ValueError):
            seg_start = seg_end = 0.0
        native_speaker = str(seg.get("speaker") or "").strip() or None
        words = [dict(w) for w in (seg.get("words") or []) if isinstance(w, dict)]
        tagged_words: list[dict[str, Any]] = []
        for word in words:
            try:
                ws = float(word.get("start") or seg_start)
                we = float(word.get("end") or ws)
            except (TypeError, ValueError):
                ws, we = seg_start, seg_end
            tagged = dict(word)
            tagged["diarization_speaker"] = _speaker_for_interval(ws, we, diarization)
            tagged_words.append(tagged)

        if tagged_words and any(w.get("diarization_speaker") for w in tagged_words):
            group: list[dict[str, Any]] = []
            current_diar_speaker: str | None = None
            for word in tagged_words:
                diar_speaker = (
                    str(word.get("diarization_speaker") or "").strip()
                    or current_diar_speaker
                    or _speaker_for_interval(seg_start, seg_end, diarization)
                )
                if group and diar_speaker != current_diar_speaker:
                    row = dict(seg)
                    row["start"] = float(group[0].get("start") or seg_start)
                    row["end"] = float(group[-1].get("end") or row["start"])
                    row["speaker"] = native_speaker or current_diar_speaker
                    row["diarization_speaker"] = current_diar_speaker
                    row["words"] = group
                    row["text"] = _join_words(group)
                    if row["text"]:
                        out.append(row)
                    group = []
                current_diar_speaker = diar_speaker
                word["diarization_speaker"] = diar_speaker
                # Keep compatibility for consumers that inspect word.speaker when
                # there is no native STT speaker prior.
                word["speaker"] = native_speaker or diar_speaker
                group.append(word)
            if group:
                row = dict(seg)
                row["start"] = float(group[0].get("start") or seg_start)
                row["end"] = float(group[-1].get("end") or row["start"])
                row["speaker"] = native_speaker or current_diar_speaker
                row["diarization_speaker"] = current_diar_speaker
                row["words"] = group
                row["text"] = _join_words(group)
                if row["text"]:
                    out.append(row)
        else:
            row = dict(seg)
            diar_speaker = _speaker_for_interval(seg_start, seg_end, diarization)
            row["speaker"] = native_speaker or diar_speaker
            row["diarization_speaker"] = diar_speaker
            out.append(row)

    for idx, row in enumerate(out):
        row["id"] = idx
    result["segments"] = out
    result["text"] = " ".join(str(x.get("text") or "").strip() for x in out if str(x.get("text") or "").strip()).strip()
    result["diarization"] = {
        "source": "sherpa_onnx",
        "applied": True,
        "interval_count": len(diarization),
        "native_speaker_prior_preserved": native_present,
        "role": "turn-boundaries",
    }
    return result


def create_diarization_backend(cfg: AppConfig) -> DiarizationBackend:
    backend = normalized_diarization_backend_id(cfg.speaker.diarization.backend)
    if backend == "off":
        return DisabledDiarizationBackend(cfg)
    if backend == "sherpa_onnx":
        return SherpaOnnxDiarizationBackend(cfg)
    raise ProviderError(f"Backend de diarisation inconnu: {backend}", kind="configuration")


def diarization_backend_catalog(cfg: AppConfig, *, probe_selected: bool = False) -> dict[str, Any]:
    selected = normalized_diarization_backend_id(cfg.speaker.diarization.backend)
    items = [DisabledDiarizationBackend(cfg).snapshot()]
    sherpa = SherpaOnnxDiarizationBackend(cfg)
    if probe_selected and selected == "sherpa_onnx":
        sherpa.ready()
    items.append(sherpa.snapshot())
    return {"selected": selected, "items": items}
