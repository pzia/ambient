#!/usr/bin/env python3
"""Nettoyage utilisateur Ambient v1, Phone Bridge, STTLoop et MOSS. Python 3.11+."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import tomllib
import uuid
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path


def fingerprint(p):
    s = p.lstat()
    return s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def transcripts(conn):
    if conn.execute("pragma integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Base corrompue")
    tables = {
        r[0] for r in conn.execute("select name from sqlite_master where type='table'")
    }
    if {"audio_files", "segments"} <= tables:
        fields = [
            "local_text",
            "teacher_text",
            "student_text",
            "human_text",
            "adjudicator_text",
        ]
        for file_id, segment, *values in conn.execute(
            "select file_id,id,local_text,teacher_text,student_text,human_text,adjudicator_text from segments order by file_id,id"
        ):
            for field, value in zip(fields, values, strict=True):
                if value:
                    yield int(file_id), int(segment), field, value.encode()
        return
    if not {"sessions", "segments"} <= tables:
        raise ValueError("Schéma inconnu")
    for sid, i, *values in conn.execute(
        "select session_id,id,raw_text,final_text,refined_text from segments order by session_id,id"
    ):
        for name, value in zip(("raw", "final", "refined"), values, strict=True):
            if value:
                yield int(sid), int(i), name, value.encode()
    if "session_documents" in tables:
        for sid, i, text in conn.execute(
            "select session_id,id,markdown from session_documents where mode in ('conversation','batch_transcript')"
        ):
            if text:
                yield int(sid), int(i), "document", text.encode()
    if "batch_transcriptions" in tables:
        for sid, i, md, raw in conn.execute(
            "select session_id,rowid,markdown,raw_markdown from batch_transcriptions"
        ):
            if md:
                yield int(sid), int(i), "markdown", md.encode()
            if raw:
                yield int(sid), int(i), "raw_markdown", raw.encode()
    if "batch_transcription_segments" in tables:
        for sid, i, text in conn.execute(
            "select b.session_id,s.id,s.text from batch_transcription_segments s left join batch_transcriptions b on s.batch_transcription_id=b.id"
        ):
            if text:
                yield int(sid), int(i), "batch", text.encode()
    if "batch_transcription_chunks" in tables:
        for sid, i, blob in conn.execute(
            "select b.session_id,c.rowid,c.segments_json from batch_transcription_chunks c left join batch_transcriptions b on c.batch_transcription_id=b.id"
        ):
            for n, item in enumerate(json.loads(blob)):
                yield int(sid), int(i), f"checkpoint-{n}", item["text"].encode()


APPS = (
    "ambient-transcriber",
    "ambient-transcriber-ui",
    "phone-bridge",
    "sttloop",
    "sttloop-work",
    "sttloop-models",
    "sttloop-tools",
    "sttloop-corpus",
    "moss-transcribe",
    "moss-transcribe.cpp",
)
COMMANDS = (
    "ambient-transcriber",
    "ambient-transcriber-ui",
    "phone-bridge",
    "sttloop",
    "moss-transcribe",
)
SERVICES = re.compile(
    r"(?:ambient-transcriber(?:-api|-ui)?(?:-v[0-9.]+)?|phone-bridge|sttloop(?:-review|-train|-runner)?|moss-transcribe)\.(?:service|timer)"
)
STORES = {
    "sttloop-work",
    "sttloop-models",
    "sttloop-corpus",
    "sttloop-tools",
    "stt-corpus",
    "retained-audio",
    "retained-audio-staging",
    "ambient-transcriber",
    "phone-bridge",
    "moss-transcribe",
    "moss-models",
}
DB_SUFFIXES = (".sqlite3", ".sqlite", ".db")
HF_MODEL = "models--OpenMOSS-Team--MOSS-Transcribe-Diarize"


def exists(p):
    return p.exists() or p.is_symlink()


def absolute(p):
    p = Path(p).expanduser()
    if not p.is_absolute() or ".." in p.parts or p.parent.resolve() != p.parent:
        raise ValueError(f"Chemin ambigu ou redirigé : {p}")
    return p


def mounts():
    result = set()
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        raw = line.split()[4]
        result.add(Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), raw)))
    return result


def stt_paths(project):
    env = project / ".env"
    options = {}
    if exists(env):
        if env.is_symlink():
            raise ValueError(f"Lien interdit : {env}")
        for line in env.read_text().splitlines():
            match = re.match(r"^\s*(?:export\s+)?(STTLOOP_[A-Z_]+)\s*=(.*)", line)
            if not match or match[1] not in {
                "STTLOOP_WORKSPACE",
                "STTLOOP_CORPUS_ROOT",
                "STTLOOP_TRAIN_MODELS_ROOT",
                "STTLOOP_TRAIN_BASE_MODEL",
                "STTLOOP_VOSK_MODEL",
                "STTLOOP_AUDIO_ROOT",
            }:
                continue
            words = shlex.split(match[2], comments=True)
            if not words or not words[0]:
                continue
            if len(words) != 1 or "$" in words[0]:
                raise ValueError(f"Chemin non résolu : {match[1]}")
            options[match[1]] = project / Path(words[0]).expanduser()
    options.setdefault("STTLOOP_WORKSPACE", project / "sttloop-work")
    options.setdefault("STTLOOP_AUDIO_ROOT", project / "audio")
    return options


class Plan:
    def __init__(self):
        home = Path.home()
        self.home = absolute(home)
        if (
            home.resolve() != home
            or home == Path("/")
            or home.stat().st_uid != os.getuid()
        ):
            raise ValueError("Domicile ambigu")
        self.roots = set()
        self.units = set()
        self.audio_inputs = set()
        self.input_configs = {}
        self.keep = {
            home / ".local/share/ambient",
            home / ".config/ambient",
            Path(__file__).resolve(),
        }
        self.warnings = set()
        self.required = set()
        self.workspaces = set()
        self.mounts = mounts()

    def add(self, path, link=False):
        if not exists(path):
            return
        path = absolute(path)
        if (
            (path.is_symlink() and not link)
            or path in self.mounts
            or self.home.is_relative_to(path)
        ):
            raise ValueError(f"Racine interdite : {path}")
        if (
            path.is_dir()
            and not path.is_symlink()
            and (
                link
                or SERVICES.fullmatch(path.name)
                or path.suffix in {".desktop", ".gguf"}
            )
        ):
            raise ValueError(f"Fichier attendu : {path}")
        if path.is_dir() and not path.is_symlink() and (path / ".git").exists():
            self.warnings.add(f"Dépôt Git conservé : {path}")
            return
        if not any(path.is_relative_to(p) for p in self.roots):
            self.roots = {p for p in self.roots if not p.is_relative_to(path)}
            self.roots.add(path)

    def store(self, p):
        if p.name not in STORES:
            raise ValueError(f"Nom de stockage non dédié : {p}")
        if not exists(p):
            self.warnings.add(f"Stockage absent : {p}")
            return
        self.add(p)

    def work_path(self, p):
        if ".." not in p.parts:
            for alias, target in self.aliases.items():
                if p.is_relative_to(alias):
                    return target / p.relative_to(alias)
        return p

    def configured(self, p):
        # A configuration string alone never authorizes deleting a shared parent.
        if not p:
            return
        p = Path(p).expanduser()
        if not p.is_absolute() or ".." in p.parts:
            self.warnings.add("Chemin configuré non absolu ou ambigu, conservé")
            return
        p = self.work_path(p)
        if any(p.is_relative_to(root) for root in self.roots):
            return
        if any(p.is_relative_to(alias) for alias in self.skipped):
            return
        for parent in (p, *p.parents):
            if parent.name in STORES and parent.is_relative_to(self.home):
                self.add(parent)
                return
        self.warnings.add(f"Hors périmètre, vérifier le montage et les options : {p}")

    def project(self, p):
        p = absolute(p)
        if (
            p.is_symlink()
            or not (p / "sttloop/config.py").is_file()
            or not (p / "sttloop/db.py").is_file()
        ):
            raise ValueError(f"Projet STTLoop non reconnu : {p}")
        if any(p.is_relative_to(k) for k in self.keep):
            raise ValueError(f"Projet dans une zone protégée : {p}")
        self.keep.add(p)
        for key, path in stt_paths(p).items():
            path = self.work_path(path)
            if key == "STTLOOP_AUDIO_ROOT":
                self.audio_inputs.add(path.resolve())
                self.input_configs.setdefault(path.resolve(), set()).add(p / ".env")
            else:
                if key == "STTLOOP_WORKSPACE" and path != p / "sttloop-work":
                    self.required.add(path)
                if path not in self.workspaces:
                    self.configured(path)
        for name in (
            ".env",
            ".venv",
            "sttloop.egg-info",
            "albert_vosk_loop.egg-info",
            ".pytest_cache",
            "sttloop-tools",
            "sttloop-work",
            "sttloop-models",
            "sttloop/__pycache__",
        ):
            self.add(p / name)
        self.warnings.add(f"Sources STTLoop conservées : {p}")

    def hot(self, p):
        p = absolute(p)
        if p.is_symlink() or not (p / "transcriber.sqlite3").is_file():
            raise ValueError(f"Base Ambient absente : {p}")
        for name in (
            "transcriber.sqlite3",
            "transcriber.sqlite3-wal",
            "transcriber.sqlite3-shm",
            "transcriber.sqlite3-journal",
            "pipewire-events.jsonl",
            "retained-audio",
            "retained-audio-staging",
            "models/whisper",
            "models/sherpa-onnx",
        ):
            self.add(p / name)

    def discover(
        self,
        projects,
        work,
        stores,
        moss,
        hot,
        workspaces,
        audio_work,
        private,
        extension,
        shared_audio,
    ):
        home = self.home
        bases = set()
        self.aliases = {}
        self.skipped = set()
        parents = {home}
        explicit = set(map(absolute, work))
        for parent in explicit:
            if parent.is_symlink() or not parent.is_dir() or parent == Path("/"):
                raise ValueError(
                    f"--work exige un répertoire réel disponible : {parent}"
                )
        if private and not audio_work:
            raise ValueError("--include-private exige --audio-work")
        for path in [*explicit, *audio_work]:
            if path.parts[:3] == ("/", "run", "media") and len(path.parts) == 6:
                old = Path("/media", *path.parts[3:])
                if not exists(old.parent):
                    self.aliases[old] = path
                    self.warnings.add(
                        f"Ancien chemin absent, correspondance explicite {old} → {path}"
                    )
        for path in audio_work:
            path = absolute(path)
            if path.name != "AudioWork" or path.is_symlink() or not path.is_dir():
                raise ValueError(f"AudioWork non reconnu : {path}")
            for name in (
                "retained-audio",
                "retained-audio-staging",
                "models/whisper",
                "models/sherpa-onnx",
            ):
                self.add(path / name)
            for name in ("speaker-samples", "attachments"):
                if private:
                    self.add(path / name)
                elif exists(path / name):
                    self.warnings.add(
                        f"Conservé sans --include-private : {path / name}"
                    )
        parents.update(explicit)
        for parent in (home / "Work", home / "work"):
            if not parent.is_symlink():
                parents.add(parent)
                continue
            try:
                target = parent.resolve(strict=True)
            except (OSError, RuntimeError):
                self.warnings.add(f"Lien inaccessible, vérifier le montage : {parent}")
                self.skipped.add(parent)
                continue
            if target in explicit:
                self.aliases[parent] = target
            else:
                self.skipped.add(parent)
                self.warnings.add(
                    f"Lien ignoré : {parent} → {target}. Après vérification, ajouter --work {shlex.quote(str(target))}"
                )
        for key, default in (
            ("DATA", ".local/share"),
            ("CONFIG", ".config"),
            ("STATE", ".local/state"),
            ("CACHE", ".cache"),
            ("RUNTIME", f"/run/user/{os.getuid()}"),
        ):
            var = "XDG_RUNTIME_DIR" if key == "RUNTIME" else f"XDG_{key}_HOME"
            locations = {Path(os.getenv(var) or home / default)}
            if key != "RUNTIME":
                locations.add(home / default)
            for base in locations:
                if not base.exists():
                    continue
                if not base.is_relative_to(home) and base != Path(
                    f"/run/user/{os.getuid()}"
                ):
                    self.warnings.add(f"XDG externe à vérifier : {base}")
                    continue
                bases.add(base)
                self.keep.add(base / "ambient")
                for name in APPS:
                    self.add(base / name)
                if key == "DATA":
                    ext = base / "gnome-shell/extensions/ambient-transcriber@local"
                    if exists(ext):
                        if extension:
                            meta = absolute(ext / "metadata.json")
                            if (
                                meta.is_symlink()
                                or json.loads(meta.read_bytes()).get("uuid") != ext.name
                            ):
                                raise ValueError("Extension GNOME non reconnue")
                            self.add(ext)
                        else:
                            self.warnings.add(
                                f"Extension conservée sans --extension : {ext}"
                            )
                if key == "CONFIG":
                    units = base / "systemd/user"
                    if units.is_dir():
                        for unit in units.iterdir():
                            if SERVICES.fullmatch(unit.name):
                                self.add(unit)
                                self.units.add(unit.name)
                            elif unit.name.endswith(".d") and SERVICES.fullmatch(
                                unit.name[:-2]
                            ):
                                self.add(unit)
                        for unit in [
                            *units.glob("*.wants/*"),
                            *units.glob("*.requires/*"),
                        ]:
                            if (
                                SERVICES.fullmatch(unit.name)
                                and unit.is_symlink()
                                and unit.resolve() == units / unit.name
                            ):
                                self.add(unit, link=True)
                                self.units.add(unit.name)
                    for app in COMMANDS:
                        self.add(base / "autostart" / (app + ".desktop"))
                if key == "DATA":
                    for app in COMMANDS:
                        self.add(base / "applications" / (app + ".desktop"))
        for cmd in COMMANDS:
            self.add(home / ".local/bin" / cmd, link=True)
        localbin = home / ".local/bin"
        if localbin.is_dir() and not localbin.is_symlink():
            for link in localbin.iterdir():
                if link.is_symlink() and link.readlink() in [
                    localbin / cmd for cmd in COMMANDS
                ]:
                    self.add(link, link=True)
                elif link.is_symlink() and str(link.readlink()) in COMMANDS:
                    self.add(link, link=True)
        for name in (".bashrc", ".bash_aliases", ".profile", ".zshrc", ".zprofile"):
            rc = home / name
            if rc.is_file() and not rc.is_symlink():
                for n, line in enumerate(
                    rc.read_text(errors="replace").splitlines(), 1
                ):
                    if any(cmd in line for cmd in COMMANDS):
                        self.warnings.add(f"Référence shell conservée : {rc} ligne {n}")
        for key in ("PHONE_BRIDGE_INSTALL_ROOT", "PHONE_BRIDGE_STATE_DIR"):
            if os.getenv(key):
                self.configured(os.environ[key])
        workspaces = set(workspaces)
        for parent in parents:
            data = parent / "sttloop-data"
            if exists(data) and (
                data.is_symlink() or not data.is_dir() or any(data.iterdir())
            ):
                if parent in explicit:
                    workspaces.add(data)
                elif data not in workspaces:
                    self.skipped.add(parent / "sttloop-data")
                    self.warnings.add(f"Base potentielle, ajouter --work {parent}")
            albert = parent / "albert-vosk-loop"
            if parent in explicit and (albert / "sttloop/config.py").is_file():
                projects.add(albert)
            for name in (
                "sttloop-work",
                "sttloop-models",
                "sttloop-tools",
                "sttloop-corpus",
                "moss-models",
            ):
                self.add(parent / name)
            for candidate in [parent / "sttloop", *parent.glob("sttloop-v[0-9]*")]:
                if (candidate / "sttloop/config.py").is_file():
                    projects.add(candidate)
        for p in workspaces:
            p = absolute(p)
            if p.is_symlink() or not (p / "state.sqlite3").is_file():
                raise ValueError(f"Base STTLoop absente : {p}")
            self.workspaces.add(p)
            for suffix in ("", "-wal", "-shm", "-journal"):
                self.add(p / ("state.sqlite3" + suffix))
            for name in ("cache", "corpus", "exports", "models"):
                self.add(p / name)
        for p in hot:
            self.hot(p)
        for p in stores:
            self.store(p)
        for p in projects:
            self.project(p)
        for base in bases:
            config = base / "ambient-transcriber/config.toml"
            if not config.exists():
                continue
            if config.is_symlink():
                raise ValueError("Configuration redirigée")
            cfg = tomllib.loads(config.read_text())
            for key, val in cfg.get("storage", {}).items():
                if key in {
                    "data_root",
                    "hot_root",
                    "database_path",
                    "retained_audio_path",
                    "retained_audio_staging_path",
                    "event_log_path",
                }:
                    if val and key in ("database_path", "hot_root", "data_root"):
                        self.required.add(Path(val).expanduser())
                    self.configured(val)
                if key == "archive_root" and val:
                    self.configured(Path(val) / "retained-audio")

            def models(section):
                for key, val in section.items():
                    if isinstance(val, dict):
                        models(val)
                    elif (
                        key in ("model_path", "download_root", "model")
                        and isinstance(val, str)
                        and val.startswith(("/", "~/"))
                    ):
                        self.configured(val)

            models(cfg)
        # Shared caches are opt-in, scoped to a single named model.
        for p in (
            home / ".cache/huggingface/hub" / HF_MODEL,
            home / ".local/share/moss",
            home / ".cache/moss",
            Path("/opt/ambient/models/moss"),
        ):
            if exists(p) and p not in moss:
                self.warnings.add(f"MOSS conservé sans --moss {p}")
        for path in moss:
            path = absolute(path)
            if not path.exists() or not (
                path.name == HF_MODEL
                or path.name == "moss"
                or re.fullmatch(r"moss-transcribe[-.\w]*\.gguf", path.name, re.I)
            ):
                raise ValueError("Chemin MOSS non reconnu")
            if path.name == "moss":
                if path.is_symlink():
                    raise ValueError("MOSS redirigé")
                for f in path.iterdir():
                    if re.fullmatch(r"moss[-.\w]*\.gguf", f.name, re.I) and f.is_file():
                        self.add(f)
                    else:
                        self.warnings.add(f"Fichier MOSS non identifié conservé : {f}")
            else:
                self.add(path)
        # Only an exact, explicitly selected Ambient recording directory
        # can override STTLoop input protection. Other protections still apply.
        selected = set(map(absolute, shared_audio))
        allowed = {base / "retained-audio" for base in audio_work}
        if not selected <= (allowed & self.roots & self.audio_inputs):
            raise ValueError(
                "--shared-audio exige l’entrée STTLoop exacte AudioWork/retained-audio sélectionnée par --audio-work"
            )
        for path in selected:
            if not path.is_dir() or path.is_symlink():
                raise ValueError(f"Dossier audio non reconnu : {path}")
            self.warnings.add(f"Suppression à la purge sans sauvegarde audio : {path}")
        for path in self.audio_inputs - selected:
            self.warnings.add(f"Entrée audio préservée : {path}")
            for root in self.roots.copy():
                if not (root.is_relative_to(path) or path.is_relative_to(root)):
                    continue
                if root in selected or not any(
                    base in root.parents for base in audio_work
                ):
                    raise ValueError(
                        f"Chevauchement avec une entrée audio protégée : {root}"
                    )
                self.roots.remove(root)
                for config in self.input_configs[path]:
                    if config in self.roots:
                        self.roots.remove(config)
                        self.warnings.add(
                            f"Configuration conservée pour protéger les passages suivants : {config}"
                        )
                self.warnings.add(f"Cible exclue car partagée avec STTLoop : {root}")
        for root in self.roots:
            if any(
                k.is_relative_to(root) or (root.is_relative_to(k) and k not in projects)
                for k in self.keep
            ):
                raise ValueError(f"Chevauchement avec un emplacement protégé : {root}")
        self.required = {self.work_path(p) for p in self.required}
        self.required = {
            p
            for p in self.required
            if p not in self.workspaces
            and not any(
                p.is_relative_to(r)
                or (r.parent == p and r.name == "transcriber.sqlite3")
                for r in self.roots
            )
        }
        for p in self.required:
            self.warnings.add(f"Stockage à monter ou à désigner explicitement : {p}")
        return self


def inventory(plan):
    result = {}
    mounted = mounts()

    def visit(path):
        st = path.lstat()
        if path in mounted or path.name == ".git" or st.st_uid != os.getuid():
            raise ValueError(f"Montage, dépôt ou propriétaire différent : {path}")
        result[path] = fingerprint(path)
        if stat.S_ISDIR(st.st_mode):
            for child in path.iterdir():
                visit(child)
        elif stat.S_ISLNK(st.st_mode):
            if path.name.endswith(DB_SUFFIXES + ("-wal", "-shm", "-journal")):
                raise ValueError(f"Lien de base interdit : {path}")
            # Only unlink the directory entry, never traverse its target.
        elif not (stat.S_ISREG(st.st_mode) or stat.S_ISSOCK(st.st_mode)):
            raise ValueError(f"Type non géré : {path}")
        elif (
            path.name.endswith(DB_SUFFIXES + ("-wal", "-shm", "-journal"))
            and st.st_nlink != 1
        ):
            raise ValueError(f"Base partagée : {path}")

    for path in sorted(plan.roots):
        absolute(path)
        visit(path)
    return result


def stop_units(plan):
    if not plan.units:
        return
    if not Path("/run/systemd/system").is_dir():
        raise ValueError("Impossible de vérifier les services systemd")
    for unit in sorted(plan.units, key=lambda name: not name.endswith(".timer")):
        subprocess.run(["systemctl", "--user", "stop", unit], check=True, timeout=60)
        state = subprocess.run(
            ["systemctl", "--user", "show", unit, "-p", "ActiveState", "--value"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if state.stdout.strip() not in ("inactive", "failed"):
            raise ValueError(f"Service encore actif : {unit}")


def check_running(files):
    for p, s in files.items():
        if p.name == "state.json" and "phone-bridge" in p.parts and stat.S_ISREG(s[2]):
            if json.loads(p.read_bytes()).get("active"):
                raise ValueError(
                    "Pont actif. Exécuter phone-bridge stop avant la purge."
                )
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid() or int(proc.name) == os.getpid():
                continue
            args = (proc / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if not args:
            continue
        exe = Path(os.fsdecode(args[0])).name
        if exe in COMMANDS or (
            exe.startswith(("python", "bash", "sh"))
            and (
                any(Path(os.fsdecode(a)).name in COMMANDS for a in args[1:3])
                or any(
                    a == b"-m"
                    and b in (b"ambient_transcriber", b"phone_bridge", b"sttloop")
                    for a, b in zip(args, args[1:], strict=False)
                )
            )
        ):
            raise ValueError(f"Processus actif à arrêter avant purge, PID {proc.name}")


def is_database(p):
    return p.name.endswith(DB_SUFFIXES) or bool(
        re.fullmatch(r".+\.(db|sqlite3?)[.-](bak|backup|[0-9-]+)", p.name)
    )


def sources(files):
    for p, info in sorted(files.items()):
        if not stat.S_ISREG(info[2]):
            continue
        if is_database(p):
            yield p, "sqlite"
        elif p.name in ("text", "lm_text.txt") and "exports" in p.parts:
            yield p, "kaldi"
        elif p.suffix.lower() in (".txt", ".md") and (
            "transcripts" in p.parts
            or re.search(
                r"-(?:conversation|batch_transcript|raw_transcript)\.md$", p.name
            )
        ):
            yield p, "transcript"


def read_sources(files):
    entries = []
    for number, (p, kind) in enumerate(sources(files), 1):
        if kind == "sqlite":
            with closing(sqlite3.connect(p.as_uri() + "?mode=ro", uri=True)) as conn:
                conn.execute("pragma trusted_schema=off")
                conn.execute("begin")
                conn.execute("select count(*) from sqlite_master").fetchone()
                before = fingerprint(p)
                rows = list(transcripts(conn))
                if before != fingerprint(p):
                    raise ValueError("Base modifiée pendant la lecture")
        else:
            data = p.read_bytes()
            data.decode("utf-8")
            rows = [(0, 0, kind, data)] if data else []
        for sid, i, version, data in rows:
            name = f"source-{number:03}/{sid}/{i}-{version}.txt"
            entries.append(
                (
                    dict(
                        source=number,
                        kind=kind,
                        session=sid,
                        version=version,
                        name=name,
                        sha256=hashlib.sha256(data).hexdigest(),
                    ),
                    data,
                )
            )
    return entries


def export(out, entries):
    manifest = dict(count=len(entries), files=[m for m, data in entries])
    with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED) as z:
        for item, data in entries:
            z.writestr(item["name"], data)
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    with zipfile.ZipFile(out) as z:
        if (
            z.testzip()
            or len(z.namelist()) != len(entries) + 1
            or len(set(z.namelist())) != len(entries) + 1
            or json.loads(z.read("manifest.json")) != manifest
        ):
            raise ValueError("Manifeste ZIP invalide")
        for item, _ in entries:
            data = z.read(item["name"])
            data.decode("utf-8")
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError("Texte altéré")
    with out.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        os.fsync(f.fileno())
    checksum = out.with_name(out.name + ".sha256")
    with checksum.open("x") as f:
        f.write(digest + "  " + out.name + "\n")
        f.flush()
        os.fsync(f.fileno())
    with directory(out.parent) as fd:
        os.fsync(fd)
    if checksum.read_text() != digest + "  " + out.name + "\n":
        raise ValueError("Empreinte invalide")
    print(len(entries), "textes vérifiés dans", out)
    return digest


@contextmanager
def directory(path):
    fd = os.open("/", os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def erase(files):
    # All descendants were enumerated. Unknown children prevent rmdir.
    for p in sorted(files, key=lambda x: len(x.parts), reverse=True):
        with directory(p.parent) as fd:
            s = os.stat(p.name, dir_fd=fd, follow_symlinks=False)
            if (s.st_dev, s.st_ino, s.st_mode) != files[p][:3]:
                raise ValueError(f"Objet remplacé : {p}")
            if stat.S_ISDIR(s.st_mode):
                os.rmdir(p.name, dir_fd=fd)
            else:
                if (
                    stat.S_ISREG(s.st_mode)
                    and (s.st_size, s.st_mtime_ns) != files[p][3:5]
                ):
                    raise ValueError(f"Objet modifié : {p}")
                os.unlink(p.name, dir_fd=fd)
            os.fsync(fd)


def persist(path, state):
    tmp = path.with_suffix(".writing")
    tmp.unlink(missing_ok=True)
    with tmp.open("x") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(state, f)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    with directory(path.parent) as fd:
        os.fsync(fd)


def resume(journal, state, out):
    # Publish both files without clobbering an unrelated destination.
    stage = absolute(Path(state["stage"]))
    if not state.get("done") and exists(stage):
        if stage.is_symlink() or fingerprint(stage)[:2] != tuple(state["identity"]):
            raise ValueError("Staging remplacé")
    for suffix in ("", ".sha256"):
        target = out.with_name(out.name + suffix)
        source = stage / target.name
        if not exists(target):
            if state.get("done"):
                raise ValueError("Archive terminée introuvable")
            os.link(source, target)
        if target.is_symlink() or not target.is_file():
            raise ValueError("Archive redirigée")
    with directory(out.parent) as fd:
        os.fsync(fd)
    with out.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != state["digest"]:
            raise ValueError("Archive modifiée")
    if target.read_text() != state["digest"] + "  " + out.name + "\n":
        raise ValueError("Empreinte modifiée")
    if not state.get("done") and stage.exists():
        for suffix in ("", ".sha256"):
            (stage / (out.name + suffix)).unlink(missing_ok=True)
        stage.rmdir()
    if state.get("done"):
        print("Opération déjà terminée. Archive vérifiée.")
        return
    if state["purge"]:
        saved = {Path(k): tuple(v) for k, v in state["files"].items()}
        plan = Plan()
        for parent, stamp in state["parents"].items():
            if fingerprint(absolute(Path(parent)))[:3] != tuple(stamp):
                raise ValueError("Montage ou répertoire changé")
        plan.roots = {Path(p) for p in state["roots"] if exists(Path(p))}
        current = inventory(plan)
        for p, stamp in current.items():
            n = 3 if stat.S_ISDIR(stamp[2]) else 5
            if p not in saved or stamp[:n] != saved[p][:n]:
                raise ValueError(f"Changement depuis la sauvegarde : {p}")
        check_running(current)
        erase(current)
        if state["reload"]:
            subprocess.run(
                ["systemctl", "--user", "daemon-reload"], check=True, timeout=30
            )
        print("Nettoyage terminé. ZIP et empreinte conservés.")
    persist(
        journal,
        dict(done=True, digest=state["digest"], stage=str(stage), args=state["args"]),
    )


def cleanup(out=None, purge=False, **options):
    if not out:
        return perform(out, purge, **options)
    out = absolute(out.absolute())
    key = hashlib.sha256(os.fsencode(out)).hexdigest()
    journal = absolute(Path.home() / (".ambient-cleanup-" + key + ".json"))
    args = json.dumps([str(out), purge, options], default=str, sort_keys=True)
    with directory(journal.parent) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if exists(journal):
            st = journal.lstat()
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.getuid()
                or st.st_mode & 0o077
            ):
                raise ValueError("Journal non privé")
            state = json.loads(journal.read_text())
            if state["args"] != args:
                raise ValueError("Reprendre avec les mêmes options et le même ZIP")
            if not state.get("building"):
                return resume(journal, state, out)
            stage = absolute(Path(state["stage"]))
            if stage.exists():
                if stage.is_symlink() or fingerprint(stage)[:2] != tuple(
                    state["identity"]
                ):
                    raise ValueError("Staging remplacé")
                (stage / out.name).unlink(missing_ok=True)
                (stage / (out.name + ".sha256")).unlink(missing_ok=True)
                stage.rmdir()
            journal.unlink()
        return perform(out, purge, journal=journal, args=args, **options)


def perform(
    out=None,
    purge=False,
    *,
    journal=None,
    args=None,
    projects=(),
    workspaces=(),
    audio_work=(),
    private=False,
    extension=False,
    shared_audio=(),
    work=(),
    hot=(),
    stores=(),
    moss=(),
    allow_empty=False,
):
    if purge and not out:
        raise ValueError("ZIP obligatoire")
    plan = Plan().discover(
        set(projects),
        work,
        stores,
        moss,
        hot,
        workspaces,
        audio_work,
        private,
        extension,
        shared_audio,
    )
    files = inventory(plan)
    sizes = dict.fromkeys(plan.roots, 0)
    for path, stamp in files.items():
        if stat.S_ISREG(stamp[2]):
            root = path
            while root not in sizes:
                root = root.parent
            sizes[root] += stamp[3]
    for p in sorted(plan.roots):
        print("Cible", p, f"({sizes[p] / 1048576:.1f} Mio logiques)")
    for p, kind in sources(files):
        print("Export", kind, p)
    for warning in sorted(plan.warnings):
        print("Attention", warning)
    print(
        len(files),
        "objets,",
        sum(s[3] for s in files.values() if stat.S_ISREG(s[2])) // 1048576,
        "Mio logiques",
    )
    if not files:
        print("Aucune cible détectée.")
        return
    if not out:
        print("Inventaire uniquement, aucune suppression.")
        return
    out = absolute(out.absolute())
    if not out.parent.is_dir() or any(out.is_relative_to(p) for p in plan.roots):
        raise ValueError("Destination interne ou indisponible")
    if exists(out) or exists(out.with_name(out.name + ".sha256")):
        raise ValueError("Destination déjà utilisée")
    if purge:
        if plan.skipped:
            raise ValueError(
                "Lien Work non vérifié, purge refusée. Vérifier le montage et utiliser --work avec le chemin réel."
            )
        if plan.required:
            raise ValueError("Stockage configuré hors inventaire, purge refusée")
        stop_units(plan)
        plan.roots = {p for p in plan.roots if exists(p)}
        files = inventory(plan)
        check_running(files)
    entries = read_sources(files)
    if not entries:
        print("Aucune transcription trouvée.")
        if purge and not allow_empty:
            raise ValueError("Purge refusée sans textes")
    # SQLite can create WAL/SHM sidecars even on a read-only connection.
    snapshot = inventory(plan)
    if set(sources(files)) != set(sources(snapshot)):
        raise ValueError("Liste des sources modifiée")
    for path, stamp in files.items():
        if (
            stat.S_ISREG(stamp[2])
            and not path.name.endswith("-shm")
            and snapshot.get(path) != stamp
        ):
            raise ValueError(f"Modification pendant la lecture : {path}")
    stage = out.parent / (".ambient-export-" + uuid.uuid4().hex)
    stage.mkdir(mode=0o700)
    persist(
        journal,
        dict(
            args=args, building=True, stage=str(stage), identity=fingerprint(stage)[:2]
        ),
    )
    digest = export(stage / out.name, entries)
    if purge and inventory(plan) != snapshot:
        raise ValueError("Données modifiées, purge refusée")
    state = dict(
        args=args,
        stage=str(stage),
        digest=digest,
        identity=fingerprint(stage)[:2],
        purge=purge,
        reload=bool(plan.units),
        files={str(p): v for p, v in snapshot.items()},
        roots=list(map(str, plan.roots)),
        parents={str(p.parent): fingerprint(p.parent)[:3] for p in plan.roots},
    )
    with directory(out.parent) as fd:
        os.fsync(fd)
    persist(journal, state)
    resume(journal, state, out)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--zip", type=Path, help="Créer et vérifier une archive neuve hors des cibles"
    )
    parser.add_argument(
        "--purge",
        action="store_true",
        help="Supprimer toutes les cibles après vérification",
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="Accepter explicitement zéro texte si toutes les sources sont lisibles",
    )
    parser.add_argument(
        "--extension",
        action="store_true",
        help="Inclure l’extension GNOME ambient-transcriber@local",
    )
    parser.add_argument(
        "--include-private",
        action="store_true",
        help="Inclure les échantillons de voix et pièces jointes AudioWork sans sauvegarde",
    )
    for option, help_text in (
        (
            "shared-audio",
            "Inclure explicitement le dossier retained-audio partagé avec STTLoop, sans sauvegarde audio",
        ),
        ("audio-work", "Dossier AudioWork contenant les pistes et modèles Whisper"),
        (
            "hot",
            "Répertoire externe contenant transcriber.sqlite3, seuls les éléments reconnus sont ciblés",
        ),
        ("sttloop", "Projet STTLoop contenant .env et sttloop/config.py"),
        ("workspace", "Espace STTLoop personnalisé contenant state.sqlite3"),
        ("work", "Dossier parent de stockages dédiés"),
        (
            "store",
            "Stockage dédié externe, par exemple sttloop-models ou retained-audio",
        ),
        ("moss", "GGUF moss-transcribe, dossier moss ou cache Hugging Face MOSS exact"),
    ):
        parser.add_argument(
            "--" + option,
            type=Path,
            action="append",
            default=[],
            help=help_text + " (chemin absolu, répétable)",
        )
    args = parser.parse_args()
    try:
        if os.getuid() == 0:
            raise ValueError("Utiliser le compte utilisateur, sans sudo")
        cleanup(
            args.zip,
            args.purge,
            projects=args.sttloop,
            workspaces=args.workspace,
            hot=args.hot,
            work=args.work,
            audio_work=args.audio_work,
            private=args.include_private,
            extension=args.extension,
            shared_audio=args.shared_audio,
            stores=args.store,
            moss=args.moss,
            allow_empty=args.allow_empty,
        )
    except (
        ValueError,
        OSError,
        sqlite3.Error,
        zipfile.BadZipFile,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
    ) as exc:
        print("Arrêt :", exc, file=sys.stderr)
        sys.exit(1)
