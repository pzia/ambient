"""Public #200 sources. Only fetch pinned data, never remote dataset code."""

import csv
import hashlib
import json
import subprocess
import time
import urllib.request
import wave
from dataclasses import dataclass
from pathlib import Path


class BenchError(RuntimeError):
    """Actionable error with no user paths or transcripts."""


@dataclass(frozen=True)
class Source:
    repo: str
    revision: str
    licence: str
    metadata: str
    metadata_sha256: str
    audio_field: str
    text_field: str
    files: dict[str, str]

    @property
    def url(self) -> str:
        return f"https://huggingface.co/datasets/{self.repo}/resolve/{self.revision}"


# Only the five files with ref_text, not the ASR hypotheses or unlabelled WAVs.
FRENCH = Source(
    "nprak26/synthetic-multilingual-speech-asr",
    "1452d40b8bc51508307201d43185dcf4886bef2e",
    "CC-BY-NC-4.0",
    "fr/manifest.jsonl",
    "6ac83e496775fe2566a29be789fa35d3c0633707c6d226f9d6b6875df004cb60",
    "wav",
    "ref_text",
    {
        "fr/fr_0.wav": "defc8976f1cee9d0fe38e0e194dbc31070cc254841e1dd4eccfeec201565e6bf",
        "fr/fr_1.wav": "8699711f26724ffed94d42f5224b1011aeb7eb7942130877681141d54ceabb51",
        "fr/fr_2.wav": "fb6238537c58236e58a1ce00ee03951d352d5bb4de9344d98375d9ece2a5fbc9",
        "fr/fr_3.wav": "1cf9319506d34ea7a9e96b9b2b0e7426afed2d669909a4adfc2a787d9aa820f7",
        "fr/fr_4.wav": "8c7b8258b60c3c4f303fa40d03ceae20b0d9096c68abb293a0beb208c8953e66",
    },
)
# The two human VoxPopuli clips (01, 03) are intentionally excluded.
SWITCH = Source(
    "Atufa/codeswitch-fr-en-kyutai-stt",
    "62c58248585038f930e6abea5dbbc7fcaf167b29",
    "CC-BY-4.0",
    "train_metadata.jsonl",
    "ddd8c79bbf5ab32f19e32f7145584d4288bf865279035638c21ed01d7ed4b0c0",
    "audio",
    "text",
    {
        "audio/02_switching_word_level_high_density_24k.wav": "2bd33ef4e8564b7b881504b3e44c2e50f65bb3a6f85a7307b9dc3197ecb833ed",
        "audio/04_switching_phrase_level_long_context_24k.wav": "b206e70d0ae379d7311e38b0ec4761199b2050d18b0ffdff313021d8d30d5743",
        "audio/05_accent_only_english_phonology_on_fr_24k.wav": "240a47312cc2761898601e6d37c891c09027f423241f49d943045ed559b175ae",
        "audio/06_switching_intrasentential_technical_24k.wav": "8993e539336990560f2b61b3c763cb3c0a6f8db38830c06028fa099684860d02",
        "audio/07_disfluency_with_switching_24k.wav": "4a62637d807b4f8ddb404caae36bc548ea1c5875559df4b5b32f23e24ca837cb",
        "audio/08_baseline_business_codeswitched_24k.wav": "26dd5a241229e770fc717d284901eebde10fd7e41eae60554f3b82f9d06f4040",
        "audio/09_baseline_casual_codeswitched_24k.wav": "f0a21fd1e9b6a6d0bdc6afc97fa20aecef02d3ae7cd8f3393e16eb1bd98835f2",
        "audio/10_baseline_technical_codeswitched_24k.wav": "c5859c2d548519deeb9a56f7048d02155f1d105b9923bd5bd40e4fd09001ae67",
    },
)
SOURCES = {"fr-en": SWITCH, "fr-vits-nc": FRENCH}
MAX_CLIP_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 60
RATE = 16000


def download(url: str, dest: Path, limit: int) -> None:
    if not url.startswith(("https://", "http://")):
        raise BenchError("URL de corpus non supportée (https:// ou http:// attendu)")
    try:
        deadline = time.monotonic() + 30
        with (
            urllib.request.urlopen(url, timeout=30) as response,
            dest.open("wb") as out,
        ):
            while data := response.read(min(limit + 1, 65536)):
                limit -= len(data)
                if limit < 0:
                    raise BenchError("Fichier du corpus trop volumineux")
                if time.monotonic() > deadline:
                    raise BenchError("Délai de téléchargement du corpus dépassé")
                out.write(data)
    except OSError as exc:
        raise BenchError(
            "Téléchargement impossible, vérifier réseau, accès et espace disque"
        ) from exc


def convert(path: Path, target: Path) -> int:
    """Decode a bounded local WAV or MP3 without following network resources."""
    try:
        pcm = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                path.suffix[1:],
                "-i",
                str(path),
                "-t",
                str(MAX_SECONDS + 1),
                "-ar",
                str(RATE),
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise BenchError(
            "Conversion impossible, vérifier FFmpeg et le fichier audio"
        ) from exc
    if not pcm or len(pcm) > MAX_SECONDS * RATE * 2:
        raise BenchError("Extrait vide ou supérieur à 60 secondes")
    with wave.open(str(target), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return round(len(pcm) * 500 / RATE)


def _segment(directory: Path, path: Path, text: str, key: str, stride: str) -> dict:
    target = directory / (key + ".wav")
    duration = convert(path, target)
    return {
        "id": key,
        "file": target.name,
        "stride": stride,
        "duration_ms": duration,
        "reference": text,
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def _public(directory: Path, name: str) -> dict:
    spec = SOURCES[name]
    meta = directory / "source.jsonl"
    download(f"{spec.url}/{spec.metadata}", meta, 256 * 1024)
    raw = meta.read_bytes()
    if hashlib.sha256(raw).hexdigest() != spec.metadata_sha256:
        raise BenchError("Checksum incompatible pour les références du corpus")
    refs: dict[str, str] = {}
    try:
        for line in raw.splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            # Some upstream paths are absolute paths on the producer's machine.
            key = Path(row[spec.audio_field]).name
            text = row[spec.text_field]
            if (
                key in refs
                or not isinstance(text, str)
                or not text.strip()
                or len(text) > 4000
            ):
                raise ValueError
            refs[key] = text
        if not all(Path(f).name in refs for f in spec.files):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise BenchError(
            "Références publiques absentes, ambiguës ou invalides"
        ) from exc
    segments: list[dict] = []
    for filename, expected in spec.files.items():
        path = directory / "input.wav"
        download(f"{spec.url}/{filename}", path, MAX_CLIP_BYTES)
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise BenchError(f"Checksum source incompatible pour {filename}")
        label = Path(filename).stem
        segments.append(
            _segment(directory, path, refs[Path(filename).name], label, name)
        )
    return {
        "version": name + "-" + spec.revision,
        "origin": f"https://huggingface.co/datasets/{spec.repo} (conversion PCM 16 kHz mono)",
        "licence": spec.licence,
        "segments": segments,
        "strates": [name],
        "metadata_sha256": spec.metadata_sha256,
    }


def _common_voice(directory: Path, root: Path) -> dict:
    """Read only the first 20 French test clips. No participant metadata in reports."""
    segments: list[dict] = []
    seen: set[str] = set()
    clips = (root / "clips").resolve()
    with (root / "test.tsv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
            filename = row.get("path") or ""
            text = (row.get("sentence") or "").strip()
            path = clips / filename
            if (
                not text
                or len(text) > 4000
                or not filename.startswith("common_voice_fr_")
                or filename in seen
                or path.name != filename
                or path.suffix != ".mp3"
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > MAX_CLIP_BYTES
            ):
                raise BenchError(
                    "Vérifier test.tsv et les MP3 du dossier français clips/"
                )
            seen.add(filename)
            segments.append(
                _segment(directory, path, text, f"cv-{len(segments):02}", "fr-test")
            )
            if len(segments) == 20:
                break
    if not segments:
        raise BenchError("Aucun extrait français dans test.tsv")
    return {
        "version": "common-voice-fr-test-v1",
        "origin": "Mozilla Common Voice FR, test.tsv (conversion PCM 16 kHz mono)",
        "licence": "CC0-1.0",
        "segments": segments,
        "strates": ["fr-test"],
    }


def prepare(directory: Path, source: str | None, common_voice: Path | None) -> None:
    try:
        directory.mkdir()
        if common_voice is not None:
            manifest = _common_voice(directory, common_voice)
        elif source is not None and source in SOURCES:
            manifest = _public(directory, source)
        else:
            raise BenchError("Source inconnue, utiliser --list-sources")
        manifest["schema"] = 1
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    except (OSError, csv.Error, UnicodeError) as exc:
        raise BenchError(
            "Corpus illisible, vérifier test.tsv, clips/ et l’espace disque"
        ) from exc
