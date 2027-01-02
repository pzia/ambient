import array
import functools
import hashlib
import json
import os
import random
import re
import subprocess as sp
import tempfile
import threading
import time
import wave
from contextlib import ExitStack
from pathlib import Path

import psutil

from . import (
    crisp_server,
    latency,
    metro,
    nano_group,
    observability,
    parakeet,
    resources,
    tiny_context,
    tiny_quality,
)
from .config import PROFILES
from .core import finish
from .store import db, root, rows, settings
from .timeline import get_reference

HASH = {
    "fr-de.tzf": "18d414e8063fc51930fde88790432d1072043f8a23962c494371471d3cdbb4dc",
    "silero_vad.onnx": "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    "nano.gguf": "8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6",
    "2b.gguf": "1d20179c4e6a1025b88be8b688e0fd3889064d81e78ba035c5dc9d1e1a722960",
    "turbo.bin": "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
    "small.bin": "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
}


@functools.lru_cache(maxsize=12)
def verified(path, mtime):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == HASH[path.name]


def model_file(profile: str) -> str:
    """Nom du fichier modèle pour un profil crispasr (#98)."""
    if profile in ("small", "turbo"):
        return profile + ".bin"
    return profile + ".gguf"


def available(profile, deep=False):
    if profile == "parakeet":
        from . import parakeet

        return parakeet.available()
    m = root() / "models"
    tiny = profile == "tiny"
    if tiny and deep:
        try:
            with (m / "tiny").open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            if (m / "tiny.sha256").read_bytes() != (digest + "  tiny\n").encode():
                return False
        except OSError:
            return False
    files = (
        [m / "fr-de.tzf", m / "silero_vad.onnx"]
        if tiny
        else [m / model_file(profile)]
    )
    return os.access(m / ("tiny" if tiny else "crispasr"), os.X_OK) and all(
        f.name in HASH
        and HASH[f.name] != "0" * 64  # #104 : aucun placeholder ne valide un profil
        and f.is_file()
        and (not deep or verified(f, f.stat().st_mtime_ns))
        for f in files
    )


def heavy():
    try:
        bat = psutil.sensors_battery()
    except OSError:
        return False
    return (
        (bat is None or bat.power_plugged is True)
        and psutil.virtual_memory().available > 5 * 1024**3
        and psutil.cpu_percent() < 70
    )


def idle_ms() -> int | None:
    """Mutter's aggregate idle counter, never actual keystrokes."""
    try:
        result = sp.check_output(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.gnome.Mutter.IdleMonitor",
                "--object-path",
                "/org/gnome/Mutter/IdleMonitor/Core",
                "--method",
                "org.gnome.Mutter.IdleMonitor.GetIdletime",
            ],
            stderr=sp.DEVNULL,
            timeout=0.8,
            text=True,
        )
    except (OSError, sp.SubprocessError):
        return None
    match = re.fullmatch(r"[(]uint64 ([0-9]+),[)]", result.strip())
    return int(match[1]) if match else None


def admission(seconds: int) -> str:
    if not heavy():
        return "POWER_OR_LOAD"
    if seconds:
        elapsed = idle_ms()
        if elapsed is None:
            return "IDLE_UNAVAILABLE"
        if elapsed < seconds * 1000:
            return "DESKTOP_ACTIVE"
    return "OK"


def reported_admission(seconds: int) -> str:
    state = admission(seconds)
    if state != "OK":
        return state
    if resources.should_preempt() or not resources.can_acquire(
        "nano", resources.JOB_AS_BYTES
    ):
        return "RESOURCE_BUDGET"
    return "OK"


def backlog_seconds() -> float:
    """#92 : durée audio totale des jobs non terminés (file d'attente)."""
    with db() as d:
        row = d.execute(
            "select coalesce(sum(assets.ms),0) from jobs join assets on assets.id=asset"
            " where jobs.state in ('pending','running','cancelling')"
        ).fetchone()
    return row[0] / 1000.0


def oldest_job_age() -> float | None:
    """#186 : âge (secondes) du plus ancien job non terminé, d'après
    ``jobs.created``. None si la file est vide. Utilisé par l'admission et la
    préemption (#92)."""
    with db() as d:
        row = d.execute(
            "select min(created) from jobs where state in ('pending','running','cancelling')"
        ).fetchone()
    created = row[0]
    if created is None:
        return None
    return max(0.0, time.time() - created)


def suggest_profiles() -> list[str]:
    """#92 : profils bornés proposés d'après les capacités détectées.

    Heuristique conservative à calibrer sur le poste cible (#89) : sur
    batterie ou charge élevée, seule la capture + TinyASR sont proposées.
    Proposition réversible : le choix effectif reste Settings.profiles,
    modifiable manuellement dans les réglages.
    """
    if not heavy():
        return ["tiny"]
    try:
        ram_gib = psutil.virtual_memory().total / 1024**3
    except OSError:
        return ["tiny"]
    if ram_gib >= 16:
        profiles = ["tiny", "nano", "2b"]
    elif ram_gib >= 8:
        profiles = ["tiny", "nano"]
    else:
        profiles = ["tiny"]
    selected = []
    for profile in profiles:
        fits = resources.can_acquire(profile, resources.reservation_bytes(profile))
        if profile == "tiny" or fits:
            selected.append(profile)
    return selected


def should_yield(j):
    with db() as d:
        c = settings(d)
        if (
            not c.live
            or j["profile"] not in c.profiles
            or d.execute(
                "select 1 from jobs where id=? and state='cancelling'", (j["id"],)
            ).fetchone()
        ):
            return True
        if j["profile"] == "tiny":
            return False
        tiny_waiting = (
            "tiny" in c.profiles
            and d.execute(
                "select 1 from jobs where profile='tiny' and state='pending' and due<=?",
                (time.time(),),
            ).fetchone()
            is not None
        )
    return (
        (tiny_waiting and available("tiny"))
        or resources.should_preempt()
        or admission(c.idle_seconds) != "OK"
    )


DECODER_NOISE_RMS = 12.0  # très faible bruit de fond au signal du décodeur


def add_decoder_noise(pcm: bytes, rms: float = DECODER_NOISE_RMS) -> bytes:
    """Ajoute un très faible bruit gaussien au PCM envoyé à TinyASR.

    Variante historique (#48), réservée au deuxième essai. Son effet sur
    Silero reste à mesurer. La graine fixe permet des comparaisons appariées.
    Les assets et le signal du contrôle de couverture restent intacts.
    """
    if rms <= 0:
        return pcm
    samples = array.array("h")
    samples.frombytes(pcm)
    rng = random.Random(0)
    for i in range(len(samples)):
        v = samples[i] + int(rng.gauss(0, rms))
        samples[i] = max(-32768, min(32767, v))
    return samples.tobytes()


class EmptyTranscript(ValueError):
    """Finale Tiny vide ou suspecte, non publiable (#76, #227).

    Porte les événements partiels pour que l'appelant les préserve.
    """

    @property
    def hypothesis(self) -> str:
        """Raw committed words for scoring only, never promote a partial."""
        return " ".join(
            w["text"] for e in self.events if e.get("type") == "commit" for w in e["words"]
        )

    code = "TINY.EMPTY_TRANSCRIPT"

    def __init__(self, events, code="TINY.EMPTY_TRANSCRIPT"):
        self.code = code
        super().__init__(code)
        self.events = events


class InferError(Exception):
    """Erreur d'inférence portant un code stable (#137).

    Ne jamais journaliser str(exc) : il peut contenir un secret ou un chemin
    privé. Seuls le code stable et des identifiants non sensibles sont loggés.
    """

    code = "JOB.INFER_ERROR"


class TinyTimeout(InferError):
    code = "TINY.TIMEOUT"


class TinyNativeExit(InferError):
    """Sortie native non zéro ou signal (#137).

    Le returncode est exposé comme identifiant non sensible ; le stderr natif
    reste jeté (DEVNULL) pour ne jamais fuiter de texte privé.
    """

    code = "TINY.NATIVE_EXIT"

    def __init__(self, returncode: int):
        super().__init__("native exit")
        self.returncode = returncode


class TinyInvalidJson(InferError):
    code = "TINY.INVALID_JSON"


class TinySpawnError(InferError):
    code = "TINY.SPAWN_ERROR"


def _record_error(d, code, attempt, profile, job_id):
    """Persiste un événement d'erreur de job dans runtime (#137, suite de #147).

    Le journal JSONL est éphémère (rotation) : sans persistance, le diagnostic
    ne peut plus classer les échecs après coup. Compteur cumulatif par code
    stable (retries et échecs terminaux, comme les événements du journal) et
    dernier événement borné. Aucune donnée sensible : code stable, numéro de
    tentative, profil, identifiant de job et horodatage — jamais str(exc),
    jamais de stderr natif, jamais de chemin.
    """
    key = "job-error-count:" + code
    row = d.execute("select value from runtime where key=?", (key,)).fetchone()
    try:
        count = int(row[0]) if row else 0
    except (TypeError, ValueError):
        count = 0
    d.execute(
        "insert or replace into runtime(key,value) values(?,?)",
        (key, str(count + 1)),
    )
    d.execute(
        "insert or replace into runtime(key,value) values('job-last-error',?)",
        (
            json.dumps(
                {
                    "code": code,
                    "attempt": attempt,
                    "profile": profile,
                    "job": job_id,
                    "at": time.time(),
                }
            ),
        ),
    )


def _has_speech(pcm: bytes) -> bool:
    """Détecte si le PCM contient au moins une trame voiced (RMS >= 180)."""
    size = 640 * 2  # 40 ms à 16 kHz
    for i in range(0, len(pcm) - size + 1, size):
        samples = array.array("h")
        samples.frombytes(pcm[i : i + size])
        if not samples:
            continue
        rms = (sum(x * x for x in samples) / len(samples)) ** 0.5
        if rms >= 180.0:
            return True
    return False


def _infer_parakeet(j, audio: Path, threads: int):
    """Inférence Parakeet (#87) via le worker persistant sherpa-onnx.

    Finale vide sur parole traitée comme pour Tiny (#76) ; en cas d'erreur
    du runtime, le recognizer est déchargé pour une reprise après crash.
    """
    from . import parakeet

    if should_yield(j):
        return None
    with wave.open(str(audio), "rb") as wav:
        pcm = wav.readframes(wav.getnframes())
    try:
        text = parakeet.transcribe(pcm, threads)
    except resources.ResourceBusy:
        return None
    except Exception:
        parakeet.unload()
        raise
    if not text.strip() and _has_speech(pcm):
        raise EmptyTranscript([])
    events = [{"text": text, "words": []}] if text.strip() else []
    return text, events


def _infer_crisp_server(j, audio: Path, profile: str, threads: int):
    """Inférence crispasr via le worker persistant HTTP (#77).

    Mappe la réponse verbose_json OpenAI-compatible vers le format events
    Ambient (segments + words avec offsets en ms). En cas d'erreur, le
    serveur est arrêté pour une reprise après crash au prochain appel.
    Limite : nano_mode n'est pas propagé via le serveur.
    """
    if should_yield(j):
        return None
    try:
        data = crisp_server.transcribe(audio, profile, threads)
    except resources.ResourceBusy:
        return None
    except Exception:
        crisp_server.stop()
        raise
    if should_yield(j):
        # Réponse reçue mais préemption demandée : on arrête le serveur pour
        # borner l'annulation (#107) au lieu d'attendre la fin du POST.
        crisp_server.stop()
        return None
    text = str(data.get("text", "")).strip()
    events = [
        {
            "text": seg.get("text", ""),
            "words": [
                {
                    "text": w.get("word", w.get("text", "")),
                    "offsets": {
                        "from": int(round(float(w.get("start", 0.0)) * 1000)),
                        "to": int(round(float(w.get("end", 0.0)) * 1000)),
                    },
                }
                for w in seg.get("words", [])
            ],
        }
        for seg in data.get("segments", [])
    ]
    return text, events


def _run_decoder(j, cmd, env, inp, output, deadline, context=None):
    profile = j["profile"]
    tiny = profile == "tiny"
    # Hashing a large file may have taken seconds. Recheck before spawn.
    if should_yield(j):
        return False
    reserved_bytes = resources.reservation_bytes(profile)
    reservation = resources.acquire(profile, reserved_bytes)
    if reservation is None:
        return False
    stack = ExitStack()
    stack.callback(resources.release, reservation)
    with stack:
        if time.monotonic() > deadline:
            raise TinyTimeout
        try:
            options = stack.enter_context(tiny_context.options(context, env)) if tiny else {"env": env}
            proc = sp.Popen(
                [
                    "prlimit",
                    f"--as={reserved_bytes}",
                    "--cpu=300",
                    "--",
                    "nice",
                    "-n",
                    "10",
                    *cmd,
                ],
                stdin=inp,
                stdout=output,
                stderr=sp.PIPE,  # #265 : métadonnées stderr, jamais le texte
                **options,
            )
        except OSError as e:
            # Binaire absent ou non exécutable (#137) : code stable, sans
            # journaliser str(exc) qui peut contenir un chemin privé.
            raise TinySpawnError from e
        # #265 : drain continu indispensable (sinon le fils bloque sur un pipe
        # plein) ; seuls des compteurs sont journalisés — jamais le texte
        # natif, qui peut contenir chemins privés, secrets ou périphériques.
        meter = metro.StderrMeter()
        stream = getattr(proc, "stderr", None)
        drainer = (
            threading.Thread(target=meter.drain, args=(stream,), daemon=True)
            if stream is not None
            else None
        )
        if drainer is not None:
            drainer.start()
        with proc as p:
            resources.attach(reservation, p)
            try:
                while p.poll() is None:
                    time.sleep(0.15 if tiny else 0.6)
                    if time.monotonic() > deadline:
                        raise TinyTimeout
                    if should_yield(j):
                        return False
                if p.returncode:
                    raise TinyNativeExit(p.returncode)
            finally:
                if p.poll() is None:
                    p.kill()
                if drainer is not None:
                    drainer.join(timeout=2)
                meter.log("stt-infer", "jobs", p.poll())
    return True


def _infer_tiny(j, audio, cmd, deadline):
    with wave.open(str(audio), "rb") as wav:
        pcm = wav.readframes(wav.getnframes())
    # Only acoustic failures advance the decode strategy.
    history = json.loads(j["events"] or "[]") if "events" in j.keys() else []
    prior = [e["events"] for e in history if e.get("type") == "tiny_attempt"]
    if history:
        prior.append([e for e in history if e.get("type") != "tiny_attempt"])
    plan = tiny_quality.PLANS[min(len(prior), len(tiny_quality.PLANS) - 1)]
    env = dict(os.environ, AMBIENT_TINY_BEAM=str(plan.beam))
    with db() as d:
        lead = get_reference(d, j["asset"]).lead_in_samples
        context = tiny_context.terms(d) if settings(d).tiny_glossary else []
    sections = tiny_quality.sections(pcm, lead) if plan.prefix else [(0, len(pcm) // 2)]
    events: list[dict] = []
    for start, end in sections:
        with tempfile.TemporaryFile() as inp, tempfile.TemporaryFile() as output:
            chunk = pcm[start * 2:end * 2]
            inp.write(bytes(plan.prefix * 2))
            inp.write(add_decoder_noise(chunk) if plan.noise else chunk)
            inp.seek(0)
            if not _run_decoder(j, cmd, env, inp, output, deadline, context):
                return None
            output.seek(0)
            try:
                batch = [event for line in output for event in json.loads(line)]
                tiny_quality.adjust_times(batch, plan.prefix, end - start, start)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                raise TinyInvalidJson from e
            if start:
                events.append({"type": "tiny_section", "offset_samples": start})
            events.extend(batch)
    try:
        text = " ".join(
            w["text"] for e in events if e["type"] == "commit" for w in e["words"]
        )
        code = tiny_quality.classify(pcm, lead, events, prior)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise TinyInvalidJson from e
    # Keep rejected hypotheses separate from the winning commits.
    events.extend({"type": "tiny_attempt", "events": old} for old in prior)
    if code:
        events.append({"type": "tiny_quality", "code": code, "beam": plan.beam,
                       "noise": plan.noise, "prefix_samples": plan.prefix})
        raise EmptyTranscript(events, code)
    return text, events


def infer(j, threads):
    m = root() / "models"
    profile = j["profile"]
    if not available(profile, True):
        raise ValueError
    audio = root() / "hot" / j["asset"]
    if hashlib.sha256(audio.read_bytes()).hexdigest() != j["sha"]:
        raise ValueError
    if profile == "parakeet":
        return _infer_parakeet(j, audio, threads)
    if profile in ("nano", "2b", "small", "turbo"):
        with db() as d:
            use_server = settings(d).crisp_server
        if use_server:
            return _infer_crisp_server(j, audio, profile, threads)
    deadline = time.monotonic() + 180
    if profile == "tiny":
        cmd = [m / "tiny", m / "fr-de.tzf", m / "silero_vad.onnx", str(threads)]
        return _infer_tiny(j, audio, cmd, deadline)
    env = None
    nano_options = []
    if profile == "nano":
        with db() as d:
            mode = settings(d).nano_mode
        nano_options = ["--transcript-mode", mode]
        # CrispASR also uses OpenBLAS, which otherwise creates its own pool.
        env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS=str(threads))
    with (
        tempfile.TemporaryDirectory() as tmp,
        tempfile.TemporaryFile() as output,
        tempfile.TemporaryFile() as inp,
    ):
        whisper = profile in ("small", "turbo")
        cmd = [
            m / "crispasr",
            "-m",
            m / model_file(profile),
            "-l",
            "fr",
            "-t",
            str(threads),
            "-f",
            audio,
            "-otxt",
            # Les modèles Whisper (.bin) ne produisent que du texte (#98).
            *([] if whisper else ["-ojf" if profile == "nano" else "-oj"]),
            *nano_options,
            "-of",
            tmp + "/out",
            "--no-gpu",
        ]
        if not _run_decoder(j, cmd, env, inp, output, deadline):
            return None
        text = Path(tmp + "/out.txt").read_text().strip()
        if profile in ("small", "turbo"):
            # Whisper (.bin) : texte seul, pas d.events word-level (#98).
            events = [{"text": text, "words": []}] if text.strip() else []
            return text, events
        with open(tmp + "/out.json") as meta:
            events = json.load(meta)["transcription"]
        if profile == "nano":
            for segment in events:
                segment["nano_mode"] = mode
        return text, events


def process_nano_group(group: list, threads: int) -> bool:
    """Traite un groupe d'extraits Nano (#75) : asset groupé, inférence,
    distribution des mots aux extraits originaux. Repli sur échec."""
    from . import nano_group

    with db(True) as d:
        aid, job_id = nano_group.build_group_asset(d, group)
        j = d.execute(
            "select jobs.*,sid,sha from jobs join assets on assets.id=asset where jobs.id=?",
            (job_id,),
        ).fetchone()
    try:
        result = infer(j, threads)
        if result is None:
            with db(True) as d:
                nano_group.discard_group_asset(d, aid, job_id)
                for row in group:
                    d.execute(
                        "update jobs set state='pending' where id=?", (row["job_id"],)
                    )
            return True
        text, events = result
        if not text.strip() or not any(s.get("text", "").strip() for s in events):
            raise ValueError("NANO.EMPTY_TRANSCRIPT")
        with db(True) as d:
            nano_group.distribute(d, group, j, text, events)
    except Exception:
        with db(True) as d:
            nano_group.discard_group_asset(d, aid, job_id)
            for row in group:
                d.execute(
                    "update jobs set state='pending',tries=tries+1,due=? where id=?",
                    (time.time() + 10, row["job_id"]),
                )
    return True


def step():
    crisp_server.stop_if_idle()
    parakeet.unload_if_idle()  # #107 : déchargement planifié du recognizer Parakeet
    with db() as d:
        c = settings(d)
        ready = {
            r[0]
            for r in d.execute(
                "select distinct profile from jobs where state='pending' and due<=?",
                (time.time(),),
            )
        }
    if not c.live:
        return False
    for profile in PROFILES:
        if profile not in ready or profile not in c.profiles or not available(profile):
            continue
        if profile != "tiny" and admission(c.idle_seconds) != "OK":
            return False
        if not resources.can_acquire(profile, resources.reservation_bytes(profile)):
            if profile == "tiny":
                resources.request_preemption()
            continue
        if profile == "nano":
            with db() as d:
                groups = nano_group.pending_groups(d)
            if groups:
                return process_nano_group(groups[0], c.threads)
        with db(True) as d:
            j = d.execute(
                "select jobs.*,sid,sha from jobs join assets on assets.id=asset where state='pending' and due<=? and profile=? order by jobs.id limit 1",
                (time.time(), profile),
            ).fetchone()
            if not j:
                continue
            # #102 : claim atomique — l'update conditionnel ne réussit que si
            # le job est encore pending (begin immediate sérialise les writers).
            cur = d.execute(
                "update jobs set state='running' where id=? and state='pending'",
                (j["id"],),
            )
            if cur.rowcount != 1:
                continue
        try:
            started = time.monotonic()
            observability.log_event(
                "JOB.STARTED",
                component="jobs",
                ids={
                    "job": j["id"],
                    "asset": j["asset"],
                    "sid": j["sid"],
                    "profile": j["profile"],
                },
            )
            result = infer(j, c.threads)
            with db(True) as d:
                if acknowledge_cancel(d, j["id"]):
                    return True
                if result is None:
                    observability.log_event(
                        "JOB.YIELDED",
                        component="jobs",
                        ids={"job": j["id"], "profile": j["profile"]},
                        duration_ms=(time.monotonic() - started) * 1000,
                    )
                    d.execute(
                        "update jobs set state='pending' where id=? and state='running'",
                        (j["id"],),
                    )
                else:
                    # Keep empty outputs measurable in infer(), but never
                    # publish one as a successful Nano consolidation.
                    if profile == "nano" and (
                        not result[0].strip()
                        or not any(segment["text"].strip() for segment in result[1])
                    ):
                        raise ValueError("NANO.EMPTY_TRANSCRIPT")
                    finish(d, j, result[0])
                    if profile == "tiny":
                        latency.final(d, j["asset"], result[0])
                    d.execute(
                        "update jobs set events=? where id=?",
                        (json.dumps(result[1]), j["id"]),
                    )
                    observability.log_event(
                        "JOB.COMPLETED",
                        component="jobs",
                        ids={
                            "job": j["id"],
                            "asset": j["asset"],
                            "sid": j["sid"],
                            "profile": j["profile"],
                        },
                        duration_ms=(time.monotonic() - started) * 1000,
                    )
        except EmptyTranscript as err:
            with db(True) as d:
                if acknowledge_cancel(d, j["id"]):
                    return True
                # Préserver les partiels pour diagnostic (#76), puis borner
                # la reprise : failed après 2 tries comme les autres erreurs.
                d.execute(
                    "update jobs set events=? where id=?",
                    (json.dumps(err.events), j["id"]),
                )
                d.execute(
                    "update jobs set tries=tries+1,due=?,state=case when tries>=2 then 'failed' else 'pending' end where id=?",
                    (time.time() + 10, j["id"]),
                )
                row = d.execute(
                    "select tries,state from jobs where id=?", (j["id"],)
                ).fetchone()
                attempt = row["tries"]
                failed = row["state"] == "failed"
                _record_error(d, err.code, attempt, j["profile"], j["id"])
            retry_event = "JOB.EMPTY_TRANSCRIPT" if err.code == EmptyTranscript.code else "JOB.INCOMPLETE"
            observability.log_event(
                "JOB.FAILED" if failed else retry_event,
                level="warning",
                component="jobs",
                error_code=err.code,
                ids={"job": j["id"], "asset": j["asset"], "profile": j["profile"]},
                attempt=attempt,
            )
        except InferError as err:
            with db(True) as d:
                if acknowledge_cancel(d, j["id"]):
                    return True
                d.execute(
                    "update jobs set tries=tries+1,due=?,state=case when tries>=2 then 'failed' else 'pending' end where id=?",
                    (time.time() + 10, j["id"]),
                )
                row = d.execute(
                    "select tries,state from jobs where id=?", (j["id"],)
                ).fetchone()
                attempt = row["tries"]
                failed = row["state"] == "failed"
                _record_error(d, err.code, attempt, j["profile"], j["id"])
            extra = {"attempt": attempt}
            if isinstance(err, TinyNativeExit):
                # Returncode natif non sensible (#137), jamais le stderr brut.
                extra["returncode"] = err.returncode
            observability.log_event(
                "JOB.FAILED" if failed else "JOB.RETRY",
                level="warning",
                component="jobs",
                error_code=err.code,
                ids={"job": j["id"], "asset": j["asset"], "profile": j["profile"]},
                **extra,
            )
        except Exception as exc:
            with db(True) as d:
                if acknowledge_cancel(d, j["id"]):
                    return True
                d.execute(
                    "update jobs set tries=tries+1,due=?,state=case when tries>=2 then 'failed' else 'pending' end where id=?",
                    (time.time() + 10, j["id"]),
                )
                row = d.execute(
                    "select tries,state from jobs where id=?", (j["id"],)
                ).fetchone()
                attempt = row["tries"]
                failed = row["state"] == "failed"
                _record_error(d, "JOB.INFER_ERROR", attempt, j["profile"], j["id"])
            # Ne jamais journaliser str(exc) : il peut contenir un secret.
            observability.log_event(
                "JOB.FAILED" if failed else "JOB.RETRY",
                level="warning",
                component="jobs",
                error_code="JOB.INFER_ERROR",
                ids={"job": j["id"], "asset": j["asset"], "profile": j["profile"]},
                attempt=attempt,
                kind=type(exc).__name__,
            )
        return True
    return False


def acknowledge_cancel(d, jid: int) -> bool:
    return (
        d.execute(
            "update jobs set state='cancelled' where id=? and state='cancelling'",
            (jid,),
        ).rowcount
        == 1
    )


def reprocess(asset: str, profile: str) -> int:
    """Retraitement ciblé d'un asset avec un profil STT.

    Crée ou réinitialise un job pour (asset, profile). La version précédente
    (texte et événements) est archivée dans job_versions dès la réinitialisation
    (#74), pour être conservée même si le nouveau passage échoue ou est annulé.
    Retourne l'id du job.
    """
    with db(True) as d:
        asset_row = d.execute("select id,sid from assets where id=?", (asset,)).fetchone()
        if not asset_row:
            raise KeyError(f"Asset {asset} introuvable")
        existing = d.execute(
            "select id,state from jobs where asset=? and profile=?", (asset, profile)
        ).fetchone()
        if existing:
            if existing["state"] in ("running", "cancelling"):
                raise ValueError(f"Job déjà en cours pour {asset}/{profile}")
            # Archive la version précédente avant de la effacer : finish()
            # ne retrouvera rien à archiver une fois result mis à null.
            prev = d.execute(
                "select result,events from jobs where id=?", (existing["id"],)
            ).fetchone()
            if prev and (prev["result"] is not None or prev["events"]):
                d.execute(
                    "insert into job_versions(job_id,asset,profile,result,events,created) values(?,?,?,?,?,?)",
                    (
                        existing["id"],
                        asset,
                        profile,
                        prev["result"],
                        prev["events"],
                        time.time(),
                    ),
                )
            d.execute(
                "update jobs set state='pending',tries=0,due=0,result=null,events=null where id=?",
                (existing["id"],),
            )
            # #206 phase 2 : un job réinitialisé par reprocess est du
            # retraitement ; l'action explicite redéfinit l'origine.
            from . import job_origin

            job_origin.mark_origin(
                d, asset, profile, job_origin.REPROCESS, overwrite=True
            )
            return existing["id"]
        # Crée un nouveau job
        cur = d.execute(
            "insert into jobs(asset,profile,state,created) values(?,?,?,unixepoch())",
            (asset, profile, "pending"),
        )
        from . import job_origin

        job_origin.mark_origin(d, asset, profile, job_origin.REPROCESS, overwrite=True)
        return cur.lastrowid


def job_versions(asset: str, profile: str) -> list[dict]:
    """Historique des versions d'un job (asset, profile)."""
    with db() as d:
        job = d.execute(
            "select id from jobs where asset=? and profile=?", (asset, profile)
        ).fetchone()
        if not job:
            return []
        return rows(
            d,
            "select id,result,events,created from job_versions where job_id=? order by created desc",
            job["id"],
        )


def compare_engines(asset: str) -> dict:
    """Compare les sorties de tous les moteurs sur un même asset.

    Retourne un dict profile -> résultat (ou None si pas de job).
    """
    with db() as d:
        results = {}
        for profile in PROFILES:
            job = d.execute(
                "select result,state from jobs where asset=? and profile=?",
                (asset, profile),
            ).fetchone()
            results[profile] = (
                {"result": job["result"], "state": job["state"]} if job else None
            )
        return results


def recover_jobs():
    with db(True) as d:
        d.execute("update jobs set state='cancelled' where state='cancelling'")
        # #102 : nettoie les assets techniques Nano interrompus (job non
        # completed) AVANT de remettre les jobs originaux en pending, pour
        # éviter un second grouping implicite et des assets orphelins.
        # Les groupes terminés (job groupé completed) conservent leur trace
        # technique, exclue des passages utilisateur par le préfixe "tech-".
        tech = d.execute(
            "select assets.id, jobs.state as jstate from assets"
            " left join jobs on jobs.asset=assets.id where assets.id like 'tech-%'"
        ).fetchall()
        for row in tech:
            if row["jstate"] != "completed":
                d.execute("delete from jobs where asset=?", (row["id"],))
                d.execute("delete from assets where id=?", (row["id"],))
                d.execute(
                    "delete from runtime where key=?", (f"timeline:{row['id']}",)
                )
                (root() / "hot" / row["id"]).unlink(missing_ok=True)
        d.execute("update jobs set state='pending' where state='running'")


def run():
    from . import workers

    recover_jobs()
    while True:
        workers.heartbeat("jobs")
        if not step():
            time.sleep(0.6)
