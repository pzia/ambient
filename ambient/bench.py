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
import re
import resource
import sqlite3
import subprocess
import sys
import tempfile
import time
import wave
import zipfile
from pathlib import Path
from typing import Any

import psutil

from . import bench_sources, glossary, jobs, scoring, store, tiny_context
from .bench_sources import BenchError
from .config import PROFILES, Settings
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


MAX_ARCHIVE_BYTES = 200 * 1024 * 1024  # #200 phase 2 : bornes de téléchargement
MAX_EXTRACT_FILES = 1000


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
    if not isinstance(manifest, dict):
        raise BenchError("Manifeste invalide")
    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise BenchError(f"Schéma de manifeste non supporté : {manifest.get('schema')}")
    for field in ("version", "origin", "licence", "segments"):
        if field not in manifest:
            raise BenchError(f"Manifeste incomplet : champ '{field}' absent")
    if any(
        not isinstance(manifest[k], str) or not manifest[k].strip()
        for k in ("version", "origin", "licence")
    ):
        raise BenchError("Version, origine ou licence de corpus invalide")
    if not isinstance(manifest["segments"], list) or not manifest["segments"]:
        raise BenchError("Corpus sans segments")
    seen: set[str] = set()
    for segment in manifest["segments"]:
        if not isinstance(segment, dict):
            raise BenchError("Segment invalide")
        key = segment.get("id")
        file = segment.get("file")
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}", key)
            or key in seen
            or not isinstance(file, str)
            or not file
            or "\x00" in file
            or not isinstance(segment.get("duration_ms"), int)
            or segment["duration_ms"] <= 0
            or not isinstance(segment.get("reference"), str)
        ):
            raise BenchError("Segment invalide ou identifiant en double")
        seen.add(key)
        audio = directory / file
        if Path(file).is_absolute() or not audio.resolve().is_relative_to(
            directory.resolve()
        ):
            raise BenchError("Chemin audio non autorisé")
        if not audio.is_file():
            raise BenchError(f"Segment audio absent : {segment.get('id')}")
        if _sha256_file(audio) != segment.get("sha256"):
            raise BenchError(f"Checksum incompatible : {segment.get('id')}")
    return manifest


def _download_archive(url: str, dest: Path) -> None:
    bench_sources.download(url, dest, MAX_ARCHIVE_BYTES)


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
            if (
                len(names) > MAX_EXTRACT_FILES
                or len(set(names)) != len(names)
                or sum(f.file_size for f in zf.infolist()) > MAX_ARCHIVE_BYTES
            ):
                raise BenchError("Archive de corpus trop volumineuse (fichiers)")
            for name in names:
                target = (directory / name).resolve()
                if not str(target).startswith(str(root) + os.sep):
                    raise BenchError(f"Chemin non autorisé dans l'archive : {name}")
            zf.extractall(directory)
    except BenchError:
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError) as e:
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


def _score_segment(segment: dict, text: str) -> dict:
    ref = scoring.normalize(segment["reference"])
    hyp = scoring.normalize(text)
    return {
        "wer": scoring.errors(ref.split(), hyp.split()) if ref else None,
        "cer": scoring.errors(ref, hyp) if ref else None,
        "reference_words": len(ref.split()),
        "hypothesis_words": len(hyp.split()),
    }


def _term_counts(terms, reference, hypothesis):
    """Count complete normalized phrases only. Never return glossary text."""
    ref = " " + scoring.normalize(reference) + " "
    hyp = " " + scoring.normalize(hypothesis) + " "
    expected = hits = extra = 0
    for term in {scoring.normalize(value) for value in terms} - {""}:
        pattern = r"(?= " + re.escape(term) + " )"
        wanted = len(re.findall(pattern, ref))
        found = len(re.findall(pattern, hyp))
        expected += wanted
        hits += min(wanted, found)
        extra += max(0, found - wanted)
    return dict(expected=expected, hits=hits, extra=extra)


def _run_profile_real(manifest: dict, profile: str, threads: int) -> dict:
    """Exécute un profil avec le moteur réel dans la base isolée."""
    if not jobs.available(profile, True):
        return {
            "profile": profile,
            "status": "blocked",
            "reason": "model_unavailable",
            "simulated": False,
        }
    with store.db() as d:
        terms = tiny_context.terms(d) if profile == "tiny" else []
    segments_result = []
    latencies = []
    hyp_words = []
    ref_words = []
    audio_seconds = 0.0
    for segment in manifest["segments"]:
        aid = f"bench-{profile}-" + segment["id"]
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
                "insert or replace into jobs(asset,profile,state,created) values(?,?, 'running', unixepoch())",
                (aid, profile),
            )
            j = d.execute(
                "select jobs.*,sid,sha from jobs join assets on assets.id=asset where jobs.asset=? and jobs.profile=?",
                (aid, profile),
            ).fetchone()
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
        audio_seconds += duration_ms / 1000.0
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
                **_score_segment(segment, text),
                **(
                    {"terms": _term_counts(terms, segment["reference"], text)}
                    if terms
                    else {}
                ),
            }
        )
        hyp_words.append(scoring.normalize(text))
        ref_words.append(scoring.normalize(segment["reference"]))
    hyp = " ".join(w for w in hyp_words if w)
    ref = " ".join(w for w in ref_words if w)
    executed = [s for s in segments_result if s["status"] == "executed"]
    statuses = {s["status"] for s in segments_result}
    return {
        "profile": profile,
        "status": "failed"
        if "failed" in statuses
        else "blocked"
        if "blocked" in statuses
        else "executed",
        "simulated": False,
        "segments": segments_result,
        "metrics": {
            "wer": scoring.errors(ref.split(), hyp.split()) if ref else None,
            "cer": scoring.errors(ref, hyp) if ref else None,
            "rtf": round((sum(latencies) / 1000.0) / audio_seconds, 3)
            if audio_seconds
            else None,
            "p95_latency_ms": _latency_p95(latencies),
            "audio_seconds": round(audio_seconds, 3),
            "executed_segments": len(executed),
            "quality_rejections": sum(bool(s["quality_code"]) for s in executed),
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
                **_score_segment(segment, hypothesis),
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
            "empty_segments": sum(
                1 for s in segments_result if s.get("empty_on_speech")
            ),
        },
    }


def _configuration() -> Settings:
    database = store.root() / "hot/db"
    if not database.is_file():
        return Settings()
    try:
        conn = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            return store.settings(conn)
        finally:
            conn.close()
    except (sqlite3.Error, ValueError, TypeError) as exc:
        raise BenchError("Configuration Ambient illisible") from exc


def _measure(manifest: dict, profile: str, threads: int, simulated: bool) -> dict:
    if simulated:
        return _run_profile_simulated(manifest, profile)
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    result = _run_profile_real(manifest, profile, threads)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    result["children_cpu_s"] = round(
        after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3
    )
    if result.get("segments"):
        if profile == "parakeet":
            files = [
                "parakeet/" + f
                for f in (
                    "encoder.int8.onnx",
                    "decoder.int8.onnx",
                    "joiner.int8.onnx",
                    "tokens.txt",
                )
            ]
        elif profile == "tiny":
            files = ["tiny", "fr-de.tzf", "silero_vad.onnx"]
        else:
            files = ["crispasr", jobs.model_file(profile)]
        result["sha256"] = {
            f: _sha256_file(store.root() / "models" / f)
            for f in files
            if (store.root() / "models" / f).is_file()
        }
    return result


def _comparison_terms() -> list[str]:
    path = store.root() / "hot/db"
    if not path.is_file():
        raise BenchError("Glossaire absent")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        terms = tiny_context.terms(conn)
    finally:
        conn.close()
    if not terms:
        raise BenchError("Aucun terme validé utilisable dans le glossaire")
    if not jobs.available("tiny", True):
        raise BenchError("TinyASR indisponible")
    try:
        probe = subprocess.run(
            [store.root() / "models/tiny", "--supports-context"],
            capture_output=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BenchError("Vérification de TinyASR impossible") from exc
    if probe.returncode or probe.stdout.strip() != b"context-v1":
        raise BenchError("Reconstruire TinyASR avec deploy/tiny.sh pour le contexte")
    return terms


def _term_summary(result):
    return {
        k: sum(s["terms"][k] for s in result.get("segments", []) if "terms" in s)
        for k in ("expected", "hits", "extra")
    }


def run_bench(
    profiles: list[str] | None = None,
    corpus_dir: Path | None = None,
    corpus_url: str | None = None,
    simulated: bool = False,
    threads: int | None = None,
    source: str | None = None,
    common_voice: Path | None = None,
    compare_glossary: bool = False,
) -> dict:
    """Exécute le benchmark complet et retourne le résultat structuré."""
    config = _configuration()
    selected = list(dict.fromkeys(config.profiles if profiles is None else profiles))
    if not selected:
        raise BenchError("Aucun profil sélectionné, préciser --profiles")
    if threads is None:
        threads = config.threads
    for p in selected:
        if p not in PROFILES:
            raise BenchError(f"Profil inconnu : {p}")
    if corpus_dir is not None and corpus_url is not None:
        raise BenchError("Utiliser --corpus ou --corpus-url, pas les deux")
    if sum(v is not None for v in (corpus_dir, corpus_url, source, common_voice)) > 1:
        raise BenchError("Choisir une seule source de corpus")
    if compare_glossary and (simulated or "tiny" not in selected):
        raise BenchError("La comparaison exige le profil tiny réel")
    terms = _comparison_terms() if compare_glossary else []
    # Modèles réels résolus AVANT isolation, liés en lecture seule ensuite
    # (jamais copiés ni modifiés, jamais téléchargés implicitement).
    real_models = (store.root() / "models").resolve()
    old_xdg = os.environ.get("XDG_DATA_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        if common_voice is not None or (source is not None and source != "fixtures"):
            corpus_dir = tmp_path / "corpus"
            bench_sources.prepare(corpus_dir, source, common_voice)
            manifest = load_and_verify_manifest(corpus_dir)
        elif corpus_url is not None:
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
        manifest_sha = _sha256_file(corpus_dir / "manifest.json")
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
            with store.db(True) as d:
                isolated = store.settings(d)
                isolated.profiles = [p for p in PROFILES if p in selected]
                isolated.threads = threads
                isolated.idle_seconds = config.idle_seconds
                isolated.nano_mode = config.nano_mode
                d.execute("update config set value=?", (isolated.model_dump_json(),))
                if terms:
                    glossary._save(
                        d, [{"term": t, "replacement": ""} for t in reversed(terms)]
                    )
            comparison = {}
            results = []
            for profile in selected:
                results.append(_measure(manifest, profile, threads, simulated))
                with store.db(True) as d:
                    d.execute("delete from jobs")
                if terms and profile == "tiny":
                    with store.db(True) as d:
                        isolated.tiny_glossary = True
                        d.execute(
                            "update config set value=?", (isolated.model_dump_json(),)
                        )
                    biased = _measure(manifest, "tiny", threads, False)
                    comparison = {
                        "term_count": len(terms),
                        "baseline": _term_summary(results[-1]),
                        "context": _term_summary(biased),
                        "with_context": biased,
                    }
                    with store.db(True) as d:
                        d.execute("delete from jobs")
            # Profils non demandés : explicitement « not_run » (jamais silencieux).
            for profile in PROFILES:
                if profile not in selected:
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
                "manifest_sha256": manifest_sha,
                "segments": [
                    {
                        k: seg[k]
                        for k in (
                            "id",
                            "stride",
                            "sha256",
                            "source_sha256",
                            "duration_ms",
                        )
                        if k in seg
                    }
                    for seg in manifest["segments"]
                ],
                "threads": threads,
                "idle_seconds": config.idle_seconds,
                "nano_mode": config.nano_mode,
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
            **({"glossary_comparison": comparison} if comparison else {}),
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
        "> Les scores incluent les hypothèses brutes rejetées au premier passage.",
        "> Vérifier les rejets avant de comparer les profils.",
        "",
        "| Profil | Statut | Simulé | WER | CER | RTF | p95 latence (ms) | Audio (s) | Segments exécutés | Vides sur parole | Rejets |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for profile in result["profiles"]:
        metrics = profile.get("metrics") or {}
        lines.append(
            "| {profile} | {status} | {simulated} | {wer} | {cer} | {rtf} | {p95} | {audio} | {executed} | {empty} | {rejected} |".format(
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
                rejected=metrics.get("quality_rejections", "—"),
            )
        )
    if comparison := result.get("glossary_comparison"):
        lines.extend(
            [
                "",
                "## TinyASR avec et sans glossaire",
                "",
                "Le tableau principal est mesuré sans contexte. Comparer uniquement les passages exécutés des deux côtés.",
                "",
                "| Contexte | Statut | WER | CER | RTF | Termes retrouvés / attendus | En trop |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        base = next(p for p in result["profiles"] if p["profile"] == "tiny")
        for label, item, counts in [
            ("Non", base, comparison["baseline"]),
            ("Oui", comparison["with_context"], comparison["context"]),
        ]:
            m = item.get("metrics", {})
            lines.append(
                f"| {label} | {item['status']} | {m.get('wer')} | {m.get('cer')} | {m.get('rtf')} | {counts['hits']} / {counts['expected']} | {counts['extra']} |"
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
    source: str | None = None,
    common_voice: str | None = None,
    compare_glossary: bool = False,
) -> None:
    """Point d'entrée CLI ``ambient bench`` (#200)."""
    if not simulated and all(
        x is None for x in (source, corpus, corpus_url, common_voice)
    ):
        source = "fr-en"
    if source is not None and source in bench_sources.SOURCES:
        spec = bench_sources.SOURCES[source]
        print(
            f"Corpus public {source} ({spec.licence}), {len(spec.files)} extraits",
            file=sys.stderr,
        )
    result = run_bench(
        source=source,
        compare_glossary=compare_glossary,
        common_voice=Path(common_voice) if common_voice else None,
        profiles=profiles,
        corpus_dir=Path(corpus) if corpus else None,
        corpus_url=corpus_url,
        simulated=simulated,
    )
    output_dir = (
        Path(output) if output else Path(tempfile.mkdtemp(prefix="ambient-bench-"))
    )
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
