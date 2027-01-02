import json
import shutil
import sqlite3
import subprocess as sp
import time
import zipfile
from datetime import UTC, datetime

from . import (
    archive,
    audio,
    job_origin,
    jobs,
    latency,
    metro,
    observability,
    resources,
    spool,
    workers,
)
from .config import PROFILES
from .store import db, root, rows, settings
from .version import VERSION, revision


def doctor(deep=False):
    with db() as d:
        c = settings(d)
        timings = latency.summary(d)
        # #206 : ventilation par segment (profil, état) avec arriéré audio et
        # ancienneté du plus ancien job non terminé du segment. Les segments
        # terminés/échoués n'ont pas d'arriéré ni d'ancienneté (None).
        stats = rows(
            d,
            "select jobs.profile as profile, jobs.state as state,"
            " count(*) as count,"
            " coalesce(sum(case when jobs.state in ('pending','running','cancelling')"
            " then assets.ms else 0 end),0) as backlog_ms,"
            " min(case when jobs.state in ('pending','running','cancelling')"
            " then jobs.created end) as oldest_created"
            " from jobs left join assets on assets.id=jobs.asset"
            " group by jobs.profile, jobs.state",
        )
        # #206 phase 2 : ventilation par origine (live/retraitement) des jobs
        # actifs, depuis les marqueurs runtime. Un job sans marqueur est
        # « indeterminé » — la ventilation n'est jamais inventée.
        origin_map = job_origin.origins_map(d)
        active = rows(
            d,
            "select asset,profile,state from jobs"
            " where state in ('pending','running','cancelling')",
        )
        by_segment: dict[tuple, dict] = {}
        for j in active:
            origin = origin_map.get(
                f"{j['asset']}:{j['profile']}", job_origin.UNKNOWN
            )
            bucket = by_segment.setdefault((j["profile"], j["state"]), {})
            bucket[origin] = bucket.get(origin, 0) + 1
        empty = d.execute(
            "select count(*) from jobs where profile='tiny' and state='completed' and trim(coalesce(result,''))=''"
        ).fetchone()[0]
        r = d.execute("select value from runtime where key='pcm'").fetchone()
        cap = d.execute(
            "select value from runtime where key='capture:stats'"
        ).fetchone()
        capture_stats = json.loads(cap[0]) if cap else None
        failed = d.execute(
            "select count(*) from jobs where state='failed'"
        ).fetchone()[0]
        # #137 (suite de #147) : codes d'erreur stables persistés dans runtime
        # par jobs._record_error — le journal JSONL seul est éphémère.
        error_counts = {}
        for rec in rows(
            d, "select key,value from runtime where key like 'job-error-count:%'"
        ):
            try:
                error_counts[rec["key"][len("job-error-count:") :]] = int(rec["value"])
            except (TypeError, ValueError):
                continue
        last_error_row = d.execute(
            "select value from runtime where key='job-last-error'"
        ).fetchone()
        failed_tries = {
            str(r["tries"]): r["n"]
            for r in rows(
                d,
                "select tries,count(*) as n from jobs where state='failed'"
                " group by tries",
            )
        }
        # #103 : purges bloquées par protection du seul exemplaire local.
        blocked = d.execute(
            "select value from runtime where key='purge:blocked'"
        ).fetchone()
        purge_blocked = int(blocked["value"]) if blocked else 0
        integrity = d.execute(
            "pragma quick_check" if deep else "select 'unchecked'"
        ).fetchone()[0]
    now = time.time()
    for rec in stats:  # #206 : secondes lisibles pour l'UI
        rec["backlog_seconds"] = rec.pop("backlog_ms") / 1000.0
        created = rec.pop("oldest_created")
        rec["oldest_age_s"] = (
            max(0.0, now - created) if created is not None else None
        )
        # #206 phase 2 : ventilation live/retraitement du segment (jobs
        # actifs uniquement ; segments terminés : dict vide).
        rec["by_origin"] = by_segment.get((rec["profile"], rec["state"]), {})
    try:
        last_error = json.loads(last_error_row[0]) if last_error_row else None
    except ValueError:
        last_error = None
    streams = (
        sum(
            0 <= audio.elapsed() - t < CAPTURE_FRAME_WINDOW_S
            for t in json.loads(r[0])
        )
        if r
        else 0
    )
    # #175 : fraîcheur et présence par source. Une source configurée absente
    # des sources voulues a disparu (débranchée, énumération muette) ; une
    # piste active sans trame dans la fenêtre est bloquée, sans jamais avoir
    # produit de trame elle est en démarrage. Les statistiques anciennes (sans
    # ``wanted`` ni ``last``) ne produisent aucun statut par source. Une source
    # vient d'être activée peut apparaître « lost » jusqu'à la publication
    # suivante (~1 s) : le statut se corrige de lui-même.
    capture_sources = {}
    lost = []
    if capture_stats and c.record:
        tick = audio.elapsed()
        tracks = capture_stats.get("tracks") or {}
        wanted = set(capture_stats.get("wanted") or ())
        for name, t in tracks.items():
            last = t.get("last") if isinstance(t, dict) else None
            if last is None:
                continue
            age = tick - last
            if age <= CAPTURE_FRAME_WINDOW_S:
                status = "ok" if t.get("frames_read") else "starting"
            else:
                status = "blocked"
            capture_sources[name] = {
                "status": status,
                "silent_s": round(max(0.0, age), 1),
            }
        if wanted and capture_stats.get("cause") is None:
            lost = sorted(set(c.sources or ()) - wanted - set(tracks))
            for name in lost:
                capture_sources[name] = {"status": "lost", "silent_s": None}
    if not c.record:
        assessment = "capture_stopped"  # arrêt volontaire
    elif capture_stats is None:
        assessment = "unknown"  # jamais publié : démarrage non observé
    elif now - capture_stats.get("updated", 0) > CAPTURE_STALE_S:
        # #153 : des statistiques « ok » périmées ne prouvent rien — le
        # processus de capture est vraisemblablement arrêté.
        assessment = "capture_stale"
    elif capture_stats["state"] == "stopped":
        assessment = "capture_starting"  # record redemandé, bascule en cours
    elif capture_stats.get("cause") == "no_space":
        assessment = "capture_no_space"  # #156 : libérer de l'espace disque
    elif capture_stats.get("cause") == "enum_error":
        assessment = "capture_enum_error"  # #156 : vérifier PipeWire / pactl
    elif capture_stats["state"] == "no_source":
        assessment = "no_source"
    elif lost:
        # #175 : une source configurée a disparu pendant que les autres
        # capturent — invisible dans les compteurs agrégés.
        assessment = "capture_source_lost"
    elif capture_stats["state"] == "degraded":
        assessment = "capture_degraded"  # trames perdues, redémarrages, écritures
    elif not capture_stats["frames_read"]:
        assessment = "capture_starting"  # démarrage : aucune trame lue
    elif not streams:
        # #153 : statistiques fraîches mais aucune trame dans la fenêtre :
        # les trames ne circulent plus, ce n'est pas une capture saine.
        assessment = "capture_blocked"
    elif any(s["status"] == "blocked" for s in capture_sources.values()):
        # #175 : blocage partiel — une source muette au-delà de la fenêtre
        # pendant que d'autres circulent (sinon capture_blocked ci-dessus).
        assessment = "capture_source_blocked"
    elif failed:
        assessment = "stt_failure"  # capture saine mais jobs STT en échec
    else:
        # Trames qui circulent : silence réel ou parole en cours.
        assessment = "capture_ok"
    return dict(
        version=VERSION,
        revision=revision(),
        sqlite=sqlite3.sqlite_version,
        integrity=integrity,
        heavy_admission=jobs.reported_admission(c.idle_seconds),
        pending_clips=spool.pending_count(),
        pending_oldest_age_s=spool.pending_oldest_age(),  # #96 : âge de la file
        capture=capture_stats,  # #96 : compteurs frames/tracks/écritures
        capture_assessment=assessment,  # #96 : silence/dégradé/échec STT
        capture_sources=capture_sources or None,  # #175 : statut par source
        job_errors={  # #137 : codes stables, dernier événement, tries des échecs
            "by_code": error_counts,
            "last": last_error,
            "failed_tries": failed_tries,
        },
        backlog_seconds=jobs.backlog_seconds(),  # #92 : file d'attente STT
        oldest_job_age=jobs.oldest_job_age(),  # #186 : âge du plus ancien job
        suggested_profiles=jobs.suggest_profiles(),  # #92 : profils bornés proposés
        space=audio.room(),
        purge_blocked=purge_blocked,  # #103 : purges bloquées (seul exemplaire)
        archive=archive.archive_status(),  # #158 : transferts en attente / échecs
        disk_free=shutil.disk_usage(root()).free,
        ffmpeg=bool(shutil.which("ffmpeg")),
        sources=len(audio.sources()),
        mounted=not c.volume or c.volume in archive.volumes(),
        record=c.record,
        live=c.live,
        streams=streams,
        models={p: jobs.available(p, deep) for p in PROFILES},
        tiny_empty=empty,
        latency_ms=timings,
        jobs=stats,
        workers=workers.list_workers(),  # #96 : heartbeats/retries observables
        resource_budget=resources.snapshot(),
    )


LOG_SERVICES = ("ambient-api.service", "ambient-core.service")
# #265 : la fenêtre par défaut couvre toute la rétention du store applicatif
# (< 12 h ET < 1 M entrées, voir ambient/metro.py) ; journald reste le repli.
DEFAULT_LOGS_WINDOW_MINUTES = 12 * 60
MAX_LOGS_BYTES = 64 * 1024 * 1024
MAX_LOGS_LINES = 1_000_000
MAX_LOG_MESSAGE_CHARS = 4096

# #153 : fraîcheur exigée avant d'annoncer une capture saine. La boucle de
# capture publie ses statistiques environ chaque seconde ; 30 s sans
# publication signifient un processus arrêté ou bloqué. Le blocage est détecté
# quand aucune trame n'a circulé dans la fenêtre de 4 s des flux actifs,
# avant que la boucle ne retire la piste muette après 5 s.
CAPTURE_STALE_S = 30.0
CAPTURE_FRAME_WINDOW_S = 4.0


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="milliseconds")


def _normalize_entry(raw, unit):
    """Normalise une entrée journald : UTC, unité, message expurgé (#135)."""
    stamp = raw.get("__REALTIME_TIMESTAMP")
    epoch: float | None
    timestamp: str | None
    try:
        epoch = int(stamp) / 1_000_000
        timestamp = _iso(epoch)
    except (TypeError, ValueError, OSError):
        epoch = None
        timestamp = None
    message = raw.get("MESSAGE", "")
    if isinstance(message, list):
        message = bytes(message).decode("utf-8", "replace")
    if not isinstance(message, str):
        message = str(message)
    try:
        parsed = json.loads(message)
    except ValueError:
        parsed = None
    if isinstance(parsed, (dict, list)):
        message = observability.redact_structure(parsed)
    else:
        message = observability.redact_text(message)
    if isinstance(message, str) and len(message) > MAX_LOG_MESSAGE_CHARS:
        message = message[:MAX_LOG_MESSAGE_CHARS] + "…[tronqué]"
    return epoch, {"timestamp": timestamp, "unit": unit, "message": message}


def _journalctl(args):
    """Appel journalctl derrière une indirection pour les tests (#135)."""
    return sp.run(args, capture_output=True, text=True, timeout=15)


def _collect_unit_logs(unit, since):
    """Collecte journald d'une unité : entrées normalisées + statut explicite."""
    try:
        r = _journalctl(
            [
                "journalctl",
                "--user",
                "-u",
                unit,
                "--since",
                f"@{int(since)}",
                "-o",
                "json",
                "--no-pager",
            ]
        )
    except FileNotFoundError:
        return [], {"status": "absent", "error": "journalctl introuvable"}
    except sp.TimeoutExpired:
        return [], {"status": "error", "error": "journalctl : délai dépassé"}
    except OSError as err:
        return [], {
            "status": "error",
            "error": observability.redact_text(str(err))[:200],
        }
    if r.returncode != 0:
        if "No journal files" in r.stderr:
            return [], {"status": "absent", "error": None}
        detail = observability.redact_text(r.stderr.strip())[:200]
        return [], {
            "status": "error",
            "error": detail or f"journalctl code {r.returncode}",
        }
    entries = []
    skipped = 0
    for line in r.stdout.splitlines():
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if isinstance(raw, dict):
            entries.append(_normalize_entry(raw, unit))
        else:
            skipped += 1
    info: dict[str, object] = {"status": "ok" if entries else "empty", "error": None}
    if skipped:
        info["skipped"] = skipped
    return entries, info


def collect_recent_logs(
    window_minutes=None,
    max_bytes=None,
    max_lines=None,
    now=None,
    source=None,
):
    """Fenêtre bornée de journaux récents, expurgée à la collecte (#135, #265).

    Retourne ``(records, manifeste)``. Les statuts distinguent journal absent,
    vide, tronqué ou illisible ; un journal vide ne produit aucun fichier.

    #265 : ``source`` vaut ``None`` (automatique), ``"store"`` ou
    ``"journald"``. En automatique, le store applicatif centralisé
    (ambient/metro) est interrogé d'abord — c'est la source primaire depuis
    #265 — et journald n'est consulté qu'en repli si le store est vide ou
    illisible. Le manifeste porte un champ ``source``.
    """
    window_minutes = (
        DEFAULT_LOGS_WINDOW_MINUTES if window_minutes is None else window_minutes
    )
    max_bytes = MAX_LOGS_BYTES if max_bytes is None else max_bytes
    max_lines = MAX_LOGS_LINES if max_lines is None else max_lines
    now = time.time() if now is None else now
    if source not in (None, "store", "journald"):
        raise ValueError(f"source inconnue : {source}")
    if source in (None, "store"):
        records, manifest = metro.collect(
            window_s=window_minutes * 60,
            max_entries=max_lines,
            max_bytes=max_bytes,
            now=now,
        )
        if records or source == "store":
            return records, manifest
    since = now - window_minutes * 60
    services = {}
    collected: list[tuple[float | None, str, dict]] = []
    for unit in LOG_SERVICES:
        entries, info = _collect_unit_logs(unit, since)
        services[unit] = info
        collected.extend((epoch, unit, record) for epoch, record in entries)
    collected.sort(key=lambda e: (e[0] is None, e[0] or 0))
    kept: list[tuple[float | None, str, dict]] = []
    total = 0
    truncated = False
    for epoch, unit, record in reversed(collected):
        size = len(json.dumps(record, ensure_ascii=False)) + 1
        fits = len(kept) < max_lines and total + size <= max_bytes
        if not fits and kept:
            truncated = True
            break
        kept.append((epoch, unit, record))
        total += size
        if not fits:
            # Au moins l'entrée la plus récente est conservée.
            truncated = True
            break
    kept.reverse()
    counts = {unit: 0 for unit in LOG_SERVICES}
    for _, unit, _ in kept:
        counts[unit] += 1
    for unit in LOG_SERVICES:
        info = services[unit]
        info["lines"] = counts[unit]
        collected_count = sum(1 for _, u, _ in collected if u == unit)
        if collected_count > counts[unit] and info["status"] == "ok":
            info["status"] = "truncated"
    epochs = [epoch for epoch, _, _ in kept if epoch is not None]
    manifest = {
        "source": "journald",
        "window_minutes": window_minutes,
        "requested_since": _iso(since),
        "collected_at": _iso(now),
        "max_bytes": max_bytes,
        "max_lines": max_lines,
        "truncated": truncated,
        "lines": len(kept),
        "bytes": total,
        "coverage": {
            "oldest": _iso(min(epochs)) if epochs else None,
            "newest": _iso(max(epochs)) if epochs else None,
        },
        "services": services,
    }
    return [record for _, _, record in kept], manifest


def build_llm_preanalysis(now=None):
    """#265 : rapport agrégé et expurgé pour préanalyse LLM.

    Uniquement des agrégats — comptes par événement/code d'erreur/composant,
    histogramme horaire, état de capture et files de jobs : aucun message
    brut, aucun nom de périphérique, aucun chemin, aucun identifiant de
    correlation. Le rapport est produit localement (CLI ``doctor --llm``) ;
    aucun envoi réseau n'a lieu, et la CLI exige le consentement
    ``allow_diagnostic`` avant de l'imprimer.
    """
    now = time.time() if now is None else now
    records, manifest = metro.collect(now=now)
    by_event: dict[str, int] = {}
    by_error: dict[str, int] = {}
    by_component: dict[str, int] = {}
    by_level: dict[str, int] = {}
    hours: dict[str, int] = {}
    for r in records:
        event = str(r.get("event") or "?")
        by_event[event] = by_event.get(event, 0) + 1
        code = r.get("error_code")
        if code:
            by_error[str(code)] = by_error.get(str(code), 0) + 1
        component = str(r.get("component") or "?")
        by_component[component] = by_component.get(component, 0) + 1
        level = str(r.get("level") or "info")
        by_level[level] = by_level.get(level, 0) + 1
        stamp = str(r.get("timestamp") or "")
        bucket = stamp[:13] if len(stamp) >= 13 else "?"
        hours[bucket] = hours.get(bucket, 0) + 1
    report = doctor()
    capture = report.get("capture") or {}
    job_errors = report.get("job_errors") or {}
    anomalies = []
    if report.get("capture_assessment") not in ("capture_ok", "capture_stopped"):
        anomalies.append(f"capture:{report.get('capture_assessment')}")
    if manifest.get("truncated"):
        anomalies.append("logs:truncated")
    if metro.write_errors():
        anomalies.append("metro:write_errors")
    for code, count in sorted(by_error.items()):
        anomalies.append(f"error:{code}x{count}")
    return {
        "kind": "ambient.llm_preanalysis",
        "version": VERSION,
        "generated_at": _iso(now),
        "retention": manifest.get("retention"),
        "window": {
            "requested_since": manifest.get("requested_since"),
            "coverage": manifest.get("coverage"),
            "lines": manifest.get("lines"),
            "truncated": manifest.get("truncated", False),
            "status": manifest.get("status"),
        },
        "counts": {
            "by_event": dict(sorted(by_event.items())),
            "by_error_code": dict(sorted(by_error.items())),
            "by_component": dict(sorted(by_component.items())),
            "by_level": dict(sorted(by_level.items())),
            "by_hour": dict(sorted(hours.items())),
        },
        "capture": {
            "assessment": report.get("capture_assessment"),
            "state": capture.get("state"),
            "cause": capture.get("cause"),
            "frames_read": capture.get("frames_read"),
            "frames_lost": capture.get("frames_lost"),
            "track_restarts": capture.get("track_restarts"),
            "write_errors": capture.get("write_errors"),
        },
        "jobs": {
            "backlog_seconds": report.get("backlog_seconds"),
            "oldest_job_age": report.get("oldest_job_age"),
            "errors_by_code": job_errors.get("by_code") or {},
            "failed_tries": job_errors.get("failed_tries"),
        },
        "workers": [
            {
                "worker": w.get("worker"),
                "state": w.get("state"),
                "retry_count": w.get("retry_count"),
                "last_error_code": w.get("last_error_code"),
            }
            for w in workers.list_workers()
        ],
        "metro": {"write_errors": metro.write_errors(), "entries": metro.count(now)},
        "anomalies": anomalies,
        "privacy": "agrege-expurge",
    }


def device_aliases(parts, extra_names=()):
    """Associe chaque nom de périphérique connu à un alias cohérent (#157).

    Les noms sont collectés dans les pistes du diagnostic, les sources voulues
    et les statuts par source (#175), les identifiants ``track`` des journaux
    et les sources configurées ; l'alias est déterministe (tri par nom) donc
    cohérent dans tout le rapport et entre exports.
    """
    names = set(extra_names)
    for part in parts:
        content = part.get("content")
        if not isinstance(content, str):
            continue
        if part["name"] == "doctor.json":
            try:
                report = json.loads(content)
            except ValueError:
                continue
            capture = report.get("capture") or {}
            tracks = capture.get("tracks") or {}
            if isinstance(tracks, dict):
                names.update(tracks)
            wanted = capture.get("wanted") or []
            if isinstance(wanted, list):
                names.update(w for w in wanted if isinstance(w, str))
            sources = report.get("capture_sources") or {}
            if isinstance(sources, dict):
                names.update(sources)
        elif part["name"] == "logs.jsonl":
            for line in content.splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                message = record.get("message")
                if isinstance(message, dict):
                    ids = message.get("ids")
                    if isinstance(ids, dict) and isinstance(ids.get("track"), str):
                        names.add(ids["track"])
    return {name: f"piste-{i + 1}" for i, name in enumerate(sorted(names))}


def anonymize_parts(parts, extra_names=()):
    """Remplace les noms de périphériques par des alias dans les exports (#157).

    Le diagnostic local (API, CLI doctor, base) conserve les vrais noms : seule
    la frontière d'export est anonymisée. Le remplacement porte sur des jetons
    JSON quotés exacts (clés et valeurs, y compris imbriquées) : le formatage
    est préservé à l'octet près et un nom préfixe d'un autre ne corrompt rien.
    """
    aliases = device_aliases(parts, extra_names)
    if not aliases:
        return parts
    anonymized = []
    for part in parts:
        part = dict(part)
        content = part.get("content")
        if isinstance(content, str):
            for name, alias in aliases.items():
                for quoted in {
                    json.dumps(name, ensure_ascii=True),
                    json.dumps(name, ensure_ascii=False),
                }:
                    content = content.replace(quoted, json.dumps(alias))
            part["content"] = content
        anonymized.append(part)
    return anonymized


def bundle_parts(deep=False, logs_window=DEFAULT_LOGS_WINDOW_MINUTES):
    """Collecte unique du bundle, partagée par les formats ZIP et texte (#136).

    Retourne ``(parts, manifeste_journaux)`` ; chaque part a ``name``, ``kind``
    (``text`` ou ``binary``), ``status`` (``inclus``, ``vide``, ``tronqué``,
    ``erreur``), ``content`` (``None`` si absent) et ``error`` éventuelle.
    """
    report = json.dumps(doctor(deep), indent=2)
    workers_report = json.dumps(workers.list_workers(), indent=2)
    try:
        records, logs_manifest = collect_recent_logs(window_minutes=logs_window)
    except Exception as err:  # la collecte ne doit jamais casser le bundle
        records = []
        logs_manifest = {
            "window_minutes": logs_window,
            "status": "error",
            "error": observability.redact_text(str(err))[:200],
            "services": {},
        }
    status_lines = "\n".join(
        f"- {unit} : {info.get('status', '?')}"
        + (f" ({info['lines']} lignes)" if "lines" in info else "")
        + (f" — {info['error']}" if info.get("error") else "")
        for unit, info in logs_manifest.get("services", {}).items()
    )
    readme = (
        "Ambient support bundle\n"
        "======================\n"
        "Contenu expurgé : doctor.json (diagnostic), workers.json (workers),\n"
        "logs.jsonl (journaux récents ré-expurgés, si non vide), logs.json\n"
        "(manifeste de collecte).\n"
        "Aucun transcript, secret, audio ou chemin privé n'est inclus.\n"
        f"Fenêtre de journaux demandée : {logs_manifest.get('window_minutes')} minutes\n"
        f"depuis {logs_manifest.get('requested_since', '?')} (UTC).\n"
        f"Couverture obtenue : {logs_manifest.get('lines', 0)} lignes, "
        f"{logs_manifest.get('coverage', {}).get('oldest') or 'n/a'} → "
        f"{logs_manifest.get('coverage', {}).get('newest') or 'n/a'}"
        f"{' (tronquée)' if logs_manifest.get('truncated') else ''}.\n"
        "Statuts par service :\n"
        f"{status_lines or '- aucun service collecté'}\n"
        "Un journal absent, vide, tronqué ou illisible est signalé ci-dessus ;\n"
        "aucun fichier vide ne vaut collecte réussie.\n"
    )
    if records:
        logs_status = "tronqué" if logs_manifest.get("truncated") else "inclus"
        logs_content = (
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
        )
        logs_error = None
    elif logs_manifest.get("status") == "error":
        logs_status, logs_content = "erreur", None
        logs_error = logs_manifest.get("error")
    else:
        logs_status, logs_content, logs_error = "vide", None, None
    parts = [
        {"name": "README.txt", "kind": "text", "status": "inclus", "content": readme},
        {"name": "doctor.json", "kind": "text", "status": "inclus", "content": report},
        {
            "name": "workers.json",
            "kind": "text",
            "status": "inclus",
            "content": workers_report,
        },
        {
            "name": "logs.json",
            "kind": "text",
            "status": "inclus",
            "content": json.dumps(logs_manifest, indent=2, ensure_ascii=False),
        },
        {
            "name": "logs.jsonl",
            "kind": "text",
            "status": logs_status,
            "content": logs_content,
            "error": logs_error,
        },
    ]
    with db() as d:
        configured = list(settings(d).sources)
    return anonymize_parts(parts, configured), logs_manifest


def support_bundle(path, deep=False, logs_window=DEFAULT_LOGS_WINDOW_MINUTES):
    """#96/#135 : archive ZIP expurgée pour le support.

    Contient doctor.json (diagnostic), workers.json (état des workers), une
    fenêtre bornée de journaux récents (logs.jsonl + manifeste logs.json) et
    un README. Ne contient jamais de transcript, secret, audio ou chemin privé :
    les rapports sont construits par expurgation par conception, et les
    journaux sont ré-expurgés lors de la collecte.
    """
    parts, _ = bundle_parts(deep, logs_window)
    with zipfile.ZipFile(path, "x") as z:
        for part in parts:
            if part["content"] is not None:
                z.writestr(part["name"], part["content"])
    return path


def format_text_export(parts, logs_manifest, now=None):
    """Export texte unique : ordre stable, métadonnées et délimiteurs (#136).

    Chaque section BEGIN indique le nombre d'octets exact du contenu : un
    contenu contenant une ligne ressemblant à un marqueur reste lisible grâce
    à ce compte, sans reformatage du contenu expurgé.
    """
    now = time.time() if now is None else now
    lines = [
        "Ambient support bundle — export texte",
        f"Version : {observability.VERSION}",
        f"Date UTC : {_iso(now)}",
        f"Fenêtre de journaux : {logs_manifest.get('window_minutes', '?')} minutes",
        "Expurgation : clés sensibles, chemins privés, bearer et JWT ré-expurgés",
        "à la collecte ; aucun transcript, secret, audio ou chemin privé.",
        "Ordre : README.txt, doctor.json, workers.json, logs.json, logs.jsonl.",
        "Chaque section BEGIN indique le nombre d'octets exact du contenu : un",
        "contenu contenant une ligne ressemblant à un marqueur reste lisible",
        "grâce à ce compte, sans reformatage du contenu.",
        "",
    ]
    for part in parts:
        name = part["name"]
        kind = part.get("kind", "text")
        content = part.get("content")
        status = "ignoré" if kind != "text" else part.get("status", "inclus")
        size = len(content.encode("utf-8")) if isinstance(content, str) else 0
        lines.append(
            f"=== BEGIN FILE {name} | type={kind} | octets={size} | statut={status} ==="
        )
        if kind == "text" and isinstance(content, str):
            lines.append(content)
        if part.get("error"):
            lines.append(f"erreur : {part['error']}")
        lines.append(f"=== END FILE {name} ===")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def support_bundle_text(path, deep=False, logs_window=DEFAULT_LOGS_WINDOW_MINUTES):
    """#136 : export texte unique partageant exactement la collecte du ZIP."""
    parts, logs_manifest = bundle_parts(deep, logs_window)
    text = format_text_export(parts, logs_manifest)
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)
    return path
