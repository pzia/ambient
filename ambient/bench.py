"""#200 : ``ambient bench`` — benchmark reproductible multi-profils.

Exécute les mêmes segments d'un corpus synthétique sur chaque profil STT
sélectionné, dans un environnement temporaire isolé : la base SQLite, la
configuration, la capture, le spool et les jobs réels de l'utilisateur ne
sont ni modifiés ni mélangés au benchmark.

- Manifeste de corpus versionné : origine, licence, segments avec références,
  empreintes SHA-256, durée et strates synthétiques. Les fixtures intégrées
  sont générées localement de façon déterministe (aucun binaire commité).
- Aucun téléchargement implicite des modèles ; les profils absents, invalides
  ou bloqués sont distingués des échecs de transcription.
- Protections secteur/CPU/RAM et préemption jamais désactivées silencieusement.
- Mode ``--simulated`` explicite : moteurs simulés étiquetés pour la CI et les
  tests, sans téléchargement de corpus ni de poids. Toute mesure simulée est
  marquée ``simulated: true`` dans les exports et le rapport.
- Exports JSON (mesures brutes pour les analyses appariées de #185) et rapport
  Markdown lisible, sans chemins absolus ni contenus audio/transcrits.

Limites documentées : un corpus synthétique ne démontre ni la qualité sur
parole humaine ni la tenue en endurance (#89/#32).
"""

import hashlib
import json
import math
import os
import resource
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
import zipfile
from pathlib import Path
from typing import Any

import psutil

from . import jobs, scoring, store
from .config import PROFILES
from .version import VERSION, revision

MANIFEST_SCHEMA = 1
SAMPLE_RATE = 16000

# Spécification des fixtures synthétiques intégrées (#200). Les fichiers WAV
# et le manifeste (avec les vrais SHA-256) sont générés à la volée de façon
# déterministe : aucun audio ni poids n'est commité ni téléchargé en CI.
CORPUS_SPEC: dict[str, Any] = {
    "version": "synthetic-fixtures-2027-01",
    "origin": "fixtures synthétiques générées localement (silence/tons), aucune parole humaine",
    "licence": "CC0-1.0 (fixtures générées par Ambient)",
    "strates": ["silence", "ton"],
    "segments": [
        {
            "id": "seg-silence-1",
            "stride": "silence",
            "duration_ms": 1000,
            "reference": "",
        },
        {
            "id": "seg-ton-1",
            "stride": "ton-440hz",
            "duration_ms": 1500,
            "reference": "ton synthétique un",
            "simulated_hypothesis": "ton synthétique un",
        },
        {
            "id": "seg-ton-2",
            "stride": "ton-880hz",
            "duration_ms": 2000,
            "reference": "deux tons synthétiques",
            "simulated_hypothesis": "deux tons",
        },
    ],
}


class BenchError(RuntimeError):
    """Erreur actionnable de bench (manifeste, checksum, corpus, réseau)."""


MAX_ARCHIVE_BYTES = 200 * 1024 * 1024  # #200 phase 2 : bornes de téléchargement
MAX_EXTRACT_FILES = 1000
DOWNLOAD_TIMEOUT_S = 30


def _sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _write_wav(path: Path, duration_ms: int, stride: str) -> None:
    """Génère un WAV synthétique déterministe (silence ou ton)."""
    frames = int(SAMPLE_RATE * duration_ms / 1000)
    frequency = 440.0 if "440" in stride else 880.0 if "880" in stride else 0.0
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        data = bytearray()
        for n in range(frames):
            if frequency:
                # Ton sinusoïdal 16 bits déterministe.
                value = int(12000 * math.sin(2 * math.pi * frequency * n / SAMPLE_RATE))
            else:
                value = 0
            data += int(value).to_bytes(2, "little", signed=True)
        wav.writeframes(bytes(data))


def materialize_corpus(directory: Path) -> dict:
    """Génère les fixtures intégrées + le manifeste avec SHA-256 réels."""
    directory.mkdir(parents=True, exist_ok=True)
    segments = []
    for spec in CORPUS_SPEC["segments"]:
        filename = spec["id"] + ".wav"
        path = directory / filename
        _write_wav(path, spec["duration_ms"], spec["stride"])
        segments.append(
            {
                "id": spec["id"],
                "stride": spec["stride"],
                "duration_ms": spec["duration_ms"],
                "reference": spec["reference"],
                "simulated_hypothesis": spec.get("simulated_hypothesis"),
                "file": filename,
                "sha256": _sha256_file(path),
            }
        )
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "version": CORPUS_SPEC["version"],
        "origin": CORPUS_SPEC["origin"],
        "licence": CORPUS_SPEC["licence"],
        "strates": CORPUS_SPEC["strates"],
        "segments": segments,
    }
    (directory / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2)
    )
    return manifest


def load_and_verify_manifest(directory: Path) -> dict:
    """Charge un manifeste de corpus et vérifie schéma, fichiers et SHA-256.

    Lève ``BenchError`` avec une erreur actionnable en cas d'écart.
    """
    path = directory / "manifest.json"
    if not path.is_file():
        raise BenchError(f"Manifeste de corpus absent : {path.name}")
    try:
        manifest = json.loads(path.read_text())
    except ValueError as e:
        raise BenchError("Manifeste de corpus invalide (JSON)") from e
    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise BenchError(f"Schéma de manifeste non supporté : {manifest.get('schema')}")
    for key in ("version", "origin", "licence", "segments"):
        if key not in manifest:
            raise BenchError(f"Manifeste incomplet : champ '{key}' absent")
    for segment in manifest["segments"]:
        audio = directory / segment.get("file", "")
        if not audio.is_file():
            raise BenchError(f"Segment audio absent : {segment.get('id')}")
        if _sha256_file(audio) != segment.get("sha256"):
            raise BenchError(f"Checksum incompatible : {segment.get('id')}")
    return manifest


def _download_archive(url: str, dest: Path) -> None:
    """Télécharge une archive ZIP de corpus depuis une source publique.

    #200 phase 2 : téléchargement uniquement à l'invocation explicite de
    ``ambient bench --corpus-url`` — jamais implicite. Borné en taille et en
    temps ; erreurs actionnables sans exposer d'URL sensible dans les logs.
    """
    if not url.startswith(("https://", "http://")):
        raise BenchError("URL de corpus non supportée (https:// ou http:// attendu)")
    try:
        with (
            urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as response,
            dest.open("wb") as f,
        ):
            shutil.copyfileobj(response, f, length=1024 * 1024)
    except (OSError, urllib.error.URLError) as e:
        raise BenchError(
            "Téléchargement du corpus impossible (réseau ou URL inaccessible)"
        ) from e
    if dest.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BenchError("Archive de corpus trop volumineuse (espace disque)")


def extract_corpus_archive(archive: Path, directory: Path) -> None:
    """Extrait une archive ZIP de corpus en validant les chemins (#200).

    Refuse le path traversal et borne le nombre de fichiers. Le manifeste et
    les checksums sont vérifiés ensuite par ``load_and_verify_manifest``.
    """
    directory.mkdir(parents=True, exist_ok=True)
    root = directory.resolve()
    try:
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            if len(names) > MAX_EXTRACT_FILES:
                raise BenchError("Archive de corpus trop volumineuse (fichiers)")
            for name in names:
                target = (directory / name).resolve()
                if not str(target).startswith(str(root) + os.sep):
                    raise BenchError(f"Chemin non autorisé dans l'archive : {name}")
            zf.extractall(directory)
    except zipfile.BadZipFile as e:
        raise BenchError("Archive de corpus invalide (ZIP illisible)") from e


def _simulated_hypothesis(segment: dict) -> str:
    """Hypothèse du moteur simulé (#200), déterministe et étiquetée."""
    return segment.get("simulated_hypothesis") or segment.get("reference", "")


def _latency_p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = min(len(ordered) - 1, int(0.95 * len(ordered)))
    return round(ordered[rank], 1)


def _run_profile_real(manifest: dict, profile: str, threads: int) -> dict:
    """Exécute un profil avec le moteur réel dans la base isolée."""
    if not jobs.available(profile, True):
        return {
            "profile": profile,
            "status": "blocked",
            "reason": "model_unavailable",
            "simulated": False,
        }
    segments_result = []
    latencies = []
    hyp_words = []
    ref_words = []
    audio_seconds = 0.0
    for segment in manifest["segments"]:
        aid = "bench-" + segment["id"]
        audio_path = Path(store.root()) / "hot" / aid
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        audio_path.write_bytes((Path(segment["_dir"]) / segment["file"]).read_bytes())
        duration_ms = segment["duration_ms"]
        sha = segment["sha256"]
        with store.db(True) as d:
            sid = d.execute("select id from sessions order by id limit 1").fetchone()
            if sid is None:
                from . import core

                sid = core.create(d)
            else:
                sid = sid[0]
            d.execute(
                "insert or replace into assets(id,sid,ms,sha) values(?,?,?,?)",
                (aid, sid, duration_ms, sha),
            )
            d.execute(
                "insert or replace into jobs(asset,profile,state,created) values(?,?, 'pending', unixepoch())",
                (aid, profile),
            )
            j = d.execute(
                "select jobs.*,sid,sha from jobs join assets on assets.id=asset where jobs.asset=? and jobs.profile=?",
                (aid, profile),
            ).fetchone()
        audio_seconds += duration_ms / 1000.0
        started = time.monotonic()
        quality_code = None
        try:
            result = jobs.infer(j, threads)
        except jobs.EmptyTranscript as exc:
            quality_code = exc.code
            result = (exc.hypothesis, exc.events)
        except Exception as exc:  # échec d'inférence : code stable, sans message privé
            segments_result.append(
                {
                    "id": segment["id"],
                    "status": "failed",
                    "error_code": type(exc).__name__,
                    "duration_ms": duration_ms,
                }
            )
            continue
        latency_ms = (time.monotonic() - started) * 1000
        if result is None:
            segments_result.append(
                {
                    "id": segment["id"],
                    "status": "blocked",
                    "reason": "preempted_or_resources",
                    "duration_ms": duration_ms,
                }
            )
            continue
        text, _events = result
        latencies.append(latency_ms)
        segments_result.append(
            {
                "id": segment["id"],
                "status": "executed",
                "duration_ms": duration_ms,
                "latency_ms": round(latency_ms, 1),
                "empty_on_speech": not text.strip() and bool(segment["reference"]),
                "quality_code": quality_code,
            }
        )
        hyp_words.append(scoring.normalize(text))
        ref_words.append(scoring.normalize(segment["reference"]))
    hyp = " ".join(w for w in hyp_words if w)
    ref = " ".join(w for w in ref_words if w)
    executed = [s for s in segments_result if s["status"] == "executed"]
    return {
        "profile": profile,
        "status": "executed",
        "simulated": False,
        "segments": segments_result,
        "metrics": {
            "wer": scoring.errors(ref.split(), hyp.split()) if ref else None,
            "cer": scoring.errors(ref, hyp) if ref else None,
            "rtf": round(
                (sum(latencies) / 1000.0) / audio_seconds, 3
            )
            if audio_seconds
            else None,
            "p95_latency_ms": _latency_p95(latencies),
            "audio_seconds": round(audio_seconds, 3),
            "executed_segments": len(executed),
            "empty_segments": sum(1 for s in executed if s.get("empty_on_speech")),
        },
    }


def _run_profile_simulated(manifest: dict, profile: str) -> dict:
    """Exécute un profil avec le moteur simulé étiqueté (#200, CI/tests)."""
    segments_result = []
    hyp_words = []
    ref_words = []
    latencies = []
    audio_seconds = 0.0
    for segment in manifest["segments"]:
        hypothesis = _simulated_hypothesis(segment)
        reference = segment.get("reference", "")
        audio_seconds += segment["duration_ms"] / 1000.0
        latencies.append(1.0)  # mesure simulée : latence factice étiquetée
        segments_result.append(
            {
                "id": segment["id"],
                "status": "executed",
                "duration_ms": segment["duration_ms"],
                "latency_ms": 1.0,
                "empty_on_speech": not hypothesis.strip() and bool(reference),
            }
        )
        hyp_words.append(scoring.normalize(hypothesis))
        ref_words.append(scoring.normalize(reference))
    hyp = " ".join(w for w in hyp_words if w)
    ref = " ".join(w for w in ref_words if w)
    return {
        "profile": profile,
        "status": "executed",
        "simulated": True,
        "segments": segments_result,
        "metrics": {
            "wer": scoring.errors(ref.split(), hyp.split()) if ref else None,
            "cer": scoring.errors(ref, hyp) if ref else None,
            "rtf": None,  # latence simulée : RTF non mesuré
            "p95_latency_ms": None,
            "audio_seconds": round(audio_seconds, 3),
            "executed_segments": len(segments_result),
            "empty_segments": sum(1 for s in segments_result if s.get("empty_on_speech")),
        },
    }


def run_bench(
    profiles: list[str] | None = None,
    corpus_dir: Path | None = None,
    corpus_url: str | None = None,
    simulated: bool = False,
    threads: int = 2,
) -> dict:
    """Exécute le benchmark complet et retourne le résultat structuré."""
    selected = list(profiles or [])
    for p in selected:
        if p not in PROFILES:
            raise BenchError(f"Profil inconnu : {p}")
    if corpus_dir is not None and corpus_url is not None:
        raise BenchError("Utiliser --corpus ou --corpus-url, pas les deux")
    # Modèles réels résolus AVANT isolation, liés en lecture seule ensuite
    # (jamais copiés ni modifiés, jamais téléchargés implicitement).
    real_models = store.root() / "models"
    old_xdg = os.environ.get("XDG_DATA_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        if corpus_url is not None:
            # #200 phase 2 : corpus public téléchargé explicitement, extrait
            # dans l'isolation puis vérifié (manifeste + SHA-256).
            archive = tmp_path / "corpus.zip"
            _download_archive(corpus_url, archive)
            corpus_dir = tmp_path / "corpus"
            extract_corpus_archive(archive, corpus_dir)
            manifest = load_and_verify_manifest(corpus_dir)
        elif corpus_dir is None:
            corpus_dir = tmp_path / "corpus"
            manifest = materialize_corpus(corpus_dir)
        else:
            manifest = load_and_verify_manifest(corpus_dir)
        for segment in manifest["segments"]:
            segment["_dir"] = str(corpus_dir)
        # Isolation complète : base SQLite, config, spool et jobs neufs.
        # L'environnement du processus est restauré à la sortie (#200).
        os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")
        try:
            store.root().mkdir(parents=True, exist_ok=True)
            if real_models.is_dir():
                (store.root() / "models").symlink_to(real_models)
            store.init()
            results = []
            for profile in selected or ["tiny"]:
                if simulated:
                    results.append(_run_profile_simulated(manifest, profile))
                else:
                    results.append(_run_profile_real(manifest, profile, threads))
            # Profils non demandés : explicitement « not_run » (jamais silencieux).
            for profile in PROFILES:
                if profile not in (selected or ["tiny"]):
                    results.append({"profile": profile, "status": "not_run"})
        finally:
            if old_xdg is None:
                os.environ.pop("XDG_DATA_HOME", None)
            else:
                os.environ["XDG_DATA_HOME"] = old_xdg
        return {
            "schema": MANIFEST_SCHEMA,
            "provenance": {
                "ambient_version": VERSION,
                "ambient_revision": revision(),
                "corpus_version": manifest["version"],
                "corpus_licence": manifest["licence"],
                "corpus_origin": manifest["origin"],
                "hardware": {
                    "cpu_count": os.cpu_count(),
                    "ram_bytes": psutil.virtual_memory().total,
                },
                "children_peak_kib": resource.getrusage(
                    resource.RUSAGE_CHILDREN
                ).ru_maxrss,
            },
            "profiles": results,
        }


def _markdown_report(result: dict) -> str:
    lines = [
        "# Rapport ambient bench (#200)",
        "",
        f"- Ambient : {result['provenance']['ambient_version']} ({result['provenance']['ambient_revision']})",
        f"- Corpus : {result['provenance']['corpus_version']} — {result['provenance']['corpus_licence']}",
        f"- Origine : {result['provenance']['corpus_origin']}",
        "",
        "> Limites : un corpus synthétique ne démontre ni la qualité sur parole",
        "> humaine ni la tenue en endurance (#89/#32).",
        "",
        "| Profil | Statut | Simulé | WER | CER | RTF | p95 latence (ms) | Audio (s) | Segments exécutés | Vides sur parole |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for profile in result["profiles"]:
        metrics = profile.get("metrics") or {}
        lines.append(
            "| {profile} | {status} | {simulated} | {wer} | {cer} | {rtf} | {p95} | {audio} | {executed} | {empty} |".format(
                profile=profile["profile"],
                status=profile["status"],
                simulated="oui" if profile.get("simulated") else "non",
                wer=metrics.get("wer"),
                cer=metrics.get("cer"),
                rtf=metrics.get("rtf"),
                p95=metrics.get("p95_latency_ms"),
                audio=metrics.get("audio_seconds"),
                executed=metrics.get("executed_segments", 0),
                empty=metrics.get("empty_segments", 0),
            )
        )
    lines.append("")
    return "\n".join(lines)


def write_reports(result: dict, output_dir: Path) -> None:
    """Écrit les exports JSON (mesures brutes #185) et le rapport Markdown.

    Aucun chemin absolu ni contenu audio/transcrit n'est inclus.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "bench.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2)
    )
    (output_dir / "rapport.md").write_text(_markdown_report(result))


def main(
    profiles: list[str] | None = None,
    corpus: str | None = None,
    corpus_url: str | None = None,
    output: str | None = None,
    simulated: bool = False,
) -> None:
    """Point d'entrée CLI ``ambient bench`` (#200)."""
    result = run_bench(
        profiles=profiles,
        corpus_dir=Path(corpus) if corpus else None,
        corpus_url=corpus_url,
        simulated=simulated,
    )
    output_dir = Path(output) if output else Path(tempfile.mkdtemp(prefix="ambient-bench-"))
    write_reports(result, output_dir)
    # Résumé JSON sur stdout, sans chemins ni contenus.
    print(
        json.dumps(
            {
                "profiles": [
                    {
                        "profile": p["profile"],
                        "status": p["status"],
                        "simulated": p.get("simulated", False),
                        "metrics": p.get("metrics"),
                    }
                    for p in result["profiles"]
                ]
            },
            ensure_ascii=False,
        )
    )
    print(f"Rapports écrits dans {output_dir}", file=sys.stderr)
