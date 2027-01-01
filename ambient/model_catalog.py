"""#93 (beta P-1) : catalogue des modèles STT et installation explicite.

Phase 1 : catalogue déclaratif partagé UI/CLI (fichiers, SHA-256, licence,
source), état d'installation vérifié par checksum, installation sur action
explicite avec écriture atomique, activation d'un profil dans
``Settings.profiles``. Le téléchargeur est injectable : aucun réseau en CI,
aucun téléchargement implicite. Les noms de fichiers proviennent EXCLUSIVEMENT
du catalogue, jamais d'une entrée utilisateur (pas de chemin arbitraire).

Exceptions CLI documentées (arbitrage #93) : ``tiny`` est construit depuis
les sources (deploy/tiny.sh, toolchain Rust) et ``parakeet`` requiert
``pip install sherpa-onnx`` plus le modèle INT8 NVIDIA ; ils ne sont pas
dans le catalogue téléchargeable.
"""

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from .config import Settings, STTProfile
from .store import root

WHISPER_REV = "5359861c739e955e79d9a303bcbc70fb988958b1"


class ModelFileSpec(BaseModel):
    name: str
    sha256: str
    url: str


class ModelSpec(BaseModel):
    profile: STTProfile
    label: str
    licence: str
    source: str
    role: str
    files: list[ModelFileSpec] = []
    note: str = ""


class ModelFileStatus(BaseModel):
    name: str
    present: bool
    sha256_ok: bool | None = None


class ModelStatus(BaseModel):
    profile: STTProfile
    label: str
    licence: str
    source: str
    role: str
    note: str = ""
    installable: bool = False  # dans le catalogue téléchargeable
    installed: bool = False
    verified: bool = False
    active: bool = False  # dans Settings.profiles
    files: list[ModelFileStatus] = []


class ModelInstallResponse(BaseModel):
    profile: STTProfile
    installed: bool
    verified: bool
    message: str


class ProfileActiveRequest(BaseModel):
    active: bool


CATALOG: dict[str, ModelSpec] = {
    "tiny": ModelSpec(
        profile="tiny",
        label="TinyASR FR-DE INT4",
        licence="Apache-2.0 (modèle), VAD Silero MIT",
        source="dkaraush/tinyasr @ c2e03f26442ab2e4b9e14c3919a85eede2f86d84",
        role="Défaut local, toujours disponible après installation initiale.",
        note="Exception CLI : construction depuis les sources (deploy/tiny.sh, toolchain Rust).",
    ),
    "nano": ModelSpec(
        profile="nano",
        label="Cohere Transcribe 2 Nano Q4_K",
        licence="Apache-2.0",
        source="cstr/cohere-transcribe-2.0-nano-GGUF @ e6ea048e799a67d0d41085ccb48d72f34a6aaecb",
        role="Reconnaissance locale rapide sur CPU.",
        files=[
            ModelFileSpec(
                name="nano.gguf",
                sha256="8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6",
                url="https://huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF/resolve/e6ea048e799a67d0d41085ccb48d72f34a6aaecb/cohere-transcribe-2-nano-q4_k.gguf",
            )
        ],
    ),
    "2b": ModelSpec(
        profile="2b",
        label="Cohere Transcribe 2 2B Q4_K",
        licence="Apache-2.0",
        source="cstr/cohere-transcribe-2.0-GGUF @ 22225efed010d41d55c7b6e188111088fab07be4",
        role="Reconnaissance locale plus précise sur CPU.",
        files=[
            ModelFileSpec(
                name="2b.gguf",
                sha256="1d20179c4e6a1025b88be8b688e0fd3889064d81e78ba035c5dc9d1e1a722960",
                url="https://huggingface.co/cstr/cohere-transcribe-2.0-GGUF/resolve/22225efed010d41d55c7b6e188111088fab07be4/cohere-transcribe-2-q4_k.gguf",
            )
        ],
    ),
    "small": ModelSpec(
        profile="small",
        label="Whisper Small Q5_1",
        licence="MIT",
        source=f"ggerganov/whisper.cpp @ {WHISPER_REV}",
        role="Reconnaissance locale via CrispASR, compromis qualité/débit.",
        files=[
            ModelFileSpec(
                name="small.bin",
                sha256="ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
                url=f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{WHISPER_REV}/ggml-small-q5_1.bin",
            )
        ],
    ),
    "turbo": ModelSpec(
        profile="turbo",
        label="Whisper Large-v3 Turbo Q5_0",
        licence="MIT",
        source=f"ggerganov/whisper.cpp @ {WHISPER_REV}",
        role="Qualité de référence locale via CrispASR.",
        files=[
            ModelFileSpec(
                name="turbo.bin",
                sha256="394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
                url=f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{WHISPER_REV}/ggml-large-v3-turbo-q5_0.bin",
            )
        ],
    ),
    "parakeet": ModelSpec(
        profile="parakeet",
        label="Parakeet TDT 0.6B v3 INT8",
        licence="CC-BY-4.0 (NVIDIA)",
        source="sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        role="Reconnaissance locale NVIDIA via worker sherpa-onnx isolé (#107).",
        note="Exception CLI : pip install sherpa-onnx + modèle INT8 dans models/parakeet/.",
    ),
}

# Profils installables par téléchargement direct (tiny/parakeet : exceptions).
INSTALLABLE = frozenset({"nano", "2b", "small", "turbo"})

Fetcher = Callable[[str, Path], None]


def _default_fetcher(url: str, dest: Path) -> None:
    """Télécharge ``url`` vers ``dest`` (appelé hors transaction, umask restrictif)."""
    import httpx

    with httpx.Client(timeout=600, follow_redirects=True, trust_env=False) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            with dest.open("wb") as f:
                for chunk in response.iter_bytes():
                    f.write(chunk)


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def get_spec(profile: str) -> ModelSpec:
    try:
        return CATALOG[profile]
    except KeyError:
        raise KeyError(profile) from None


def model_status(d, profile: str) -> ModelStatus:
    """État d'un modèle : présence, checksum, activation dans Settings.profiles."""
    spec = get_spec(profile)
    c = Settings.model_validate_json(
        d.execute("select value from config where id=1").fetchone()[0]
    )
    models_dir = root() / "models"
    files: list[ModelFileStatus] = []
    for f in spec.files:
        path = models_dir / f.name
        present = path.is_file()
        files.append(
            ModelFileStatus(
                name=f.name,
                present=present,
                sha256_ok=_sha256(path) == f.sha256 if present else None,
            )
        )
    installed = bool(spec.files) and all(f.present for f in files)
    verified = installed and all(f.sha256_ok for f in files)
    return ModelStatus(
        profile=spec.profile,
        label=spec.label,
        licence=spec.licence,
        source=spec.source,
        role=spec.role,
        note=spec.note,
        installable=spec.profile in INSTALLABLE,
        installed=installed,
        verified=verified,
        active=spec.profile in c.profiles,
        files=files,
    )


def list_models(d) -> list[ModelStatus]:
    return [model_status(d, p) for p in CATALOG]


class ModelInstallError(Exception):
    """Erreur actionnable d'installation (checksum, réseau, écriture)."""


def install_model(profile: str, fetcher: Fetcher | None = None) -> ModelInstallResponse:
    """#93 : installe un modèle SUR ACTION EXPLICITE.

    Télécharge chaque fichier du catalogue vers ``<name>.new`` dans
    ``models/``, vérifie le SHA-256, puis rename atomique. Aucun téléchargement
    implicite : cette fonction n'est appelée que par un endpoint dédié.
    ``fetcher`` est injectable (tests sans réseau).
    """
    spec = get_spec(profile)
    if spec.profile not in INSTALLABLE:
        raise ModelInstallError(
            f"Le profil {profile} n'est pas installable par téléchargement : {spec.note}"
        )
    if not spec.files:
        raise ModelInstallError(f"Le profil {profile} n'a aucun fichier à installer.")
    fetcher = fetcher or _default_fetcher
    models_dir = root() / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    old_umask = os.umask(0o077)
    try:
        for f in spec.files:
            tmp = models_dir / (f.name + ".new")
            final = models_dir / f.name
            try:
                fetcher(f.url, tmp)
                if not tmp.is_file():
                    raise ModelInstallError(f"Téléchargement incomplet : {f.name}")
                if _sha256(tmp) != f.sha256:
                    tmp.unlink(missing_ok=True)
                    raise ModelInstallError(
                        f"Checksum invalide pour {f.name} — téléchargement abandonné, "
                        "fichier existant conservé."
                    )
                os.replace(tmp, final)
            except ModelInstallError:
                raise
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                raise ModelInstallError(
                    f"Échec du téléchargement de {f.name} : {type(exc).__name__}. "
                    "Vérifiez la connexion et réessayez."
                ) from None
    finally:
        os.umask(old_umask)
    return ModelInstallResponse(
        profile=spec.profile,
        installed=True,
        verified=True,
        message=f"{spec.label} installé et checksum vérifié.",
    )


def set_profile_active(d, profile: str, active: bool) -> ModelStatus:
    """#93 : active/désactive un profil dans Settings.profiles (config persistée).

    L'activation n'installe rien : installer d'abord via install_model. Un
    profil installable non vérifié ne peut pas être activé (erreur actionnable).
    """
    spec = get_spec(profile)
    if active and spec.profile in INSTALLABLE:
        status = model_status(d, profile)
        if not status.verified:
            raise ModelInstallError(
                f"Le profil {profile} n'est pas installé et vérifié — installez-le d'abord."
            )
    row = d.execute("select value from config where id=1").fetchone()
    c = Settings.model_validate_json(row[0])
    profiles = list(c.profiles)
    p = spec.profile
    if active and p not in profiles:
        profiles.append(p)
    elif not active and p in profiles:
        profiles.remove(p)
    if not profiles:
        profiles = ["tiny"]  # tiny reste le défaut plancher
    c.profiles = profiles
    d.execute("update config set value=? where id=1", (c.model_dump_json(),))
    return model_status(d, profile)
