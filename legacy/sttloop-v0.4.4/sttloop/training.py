from __future__ import annotations

import fcntl
import os
import shlex
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .db import db
from .exporter import export_kaldi


def _resolve_training_tool(name: str, preferred_dir_env: str | None = None) -> str:
    """Resolve a training binary, optionally preferring a dedicated toolchain directory."""
    if preferred_dir_env:
        raw = os.getenv(preferred_dir_env)
        if raw:
            candidate = Path(raw).expanduser().resolve() / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    hint = f" (ou configurez {preferred_dir_env})" if preferred_dir_env else ""
    raise RuntimeError(f"Outil d'entraînement manquant: {name}{hint}")


def _training_runtime_env() -> dict[str, str]:
    env = os.environ.copy()
    libdirs = os.getenv("STTLOOP_OPENFST_LIB_DIRS", "").strip()
    if libdirs:
        old = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = libdirs + ((":" + old) if old else "")
    ngram_lib = os.getenv("STTLOOP_OPENFST_NGRAM_LIB", "").strip()
    if ngram_lib:
        p = Path(ngram_lib).expanduser().resolve()
        if not p.is_file():
            raise RuntimeError(f"STTLOOP_OPENFST_NGRAM_LIB introuvable: {p}")
        old = env.get("LD_PRELOAD", "")
        env["LD_PRELOAD"] = str(p) + ((":" + old) if old else "")
    return env



def _write_oov_report(text: Path, words: Path, report: Path) -> Counter[str]:
    """Écrit les tokens LM absents du symbol table Vosk.

    L'adaptation LM ne modifie pas le lexique/acoustique : les OOV seront donc
    compilés vers ``[unk]``. Le rapport permet de préparer une future étape
    lexique/G2P sans bloquer l'entraînement courant.
    """
    vocabulary: set[str] = set()
    for raw in words.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            symbol, _label = raw.rsplit(maxsplit=1)
        except ValueError:
            continue
        vocabulary.add(symbol)

    if "[unk]" not in vocabulary:
        raise RuntimeError(f"Le symbol table Vosk ne contient pas [unk]: {words}")

    counts: Counter[str] = Counter()
    with text.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            for token in line.split():
                if token not in vocabulary:
                    counts[token] += 1

    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8") as fh:
        fh.write("# OOV STTLoop — tokens mappés vers [unk] pendant l'adaptation LM\n")
        fh.write("# token\toccurrences\n")
        for token, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            fh.write(f"{token}\t{count}\n")
    return counts

def adapt_vosk_lm(export_dir: Path, model_dir: Path, output_dir: Path) -> Path:
    """Adaptation LM Vosk/OpenGRM sans nouveaux mots.

    Reproduit la méthode documentée par Vosk. Une toolchain OpenFST dédiée peut
    être fournie avec STTLOOP_OPENFST_BIN_DIR / STTLOOP_OPENFST_LIB_DIRS /
    STTLOOP_OPENFST_NGRAM_LIB afin de lire et écrire le ``Gr.fst`` de type
    ``ngram`` sans dépendre de l'OpenFST livré par Ubuntu. Les mots absents du
    symbol table sont recensés dans ``oov.txt`` puis compilés vers ``[unk]``.
    """
    fstsymbols = _resolve_training_tool("fstsymbols", "STTLOOP_OPENFST_BIN_DIR")
    farcompilestrings = _resolve_training_tool("farcompilestrings", "STTLOOP_OPENFST_BIN_DIR")
    fstconvert = _resolve_training_tool("fstconvert", "STTLOOP_OPENFST_BIN_DIR")
    ngramcount = _resolve_training_tool("ngramcount", "STTLOOP_OPENGRM_BIN_DIR")
    ngrammake = _resolve_training_tool("ngrammake", "STTLOOP_OPENGRM_BIN_DIR")

    text = export_dir / "lm_text.txt"
    if not text.exists():
        raise RuntimeError(f"Corpus LM absent: {text}")
    if output_dir.exists():
        raise RuntimeError(f"La sortie existe déjà: {output_dir}")
    shutil.copytree(model_dir, output_dir)

    candidates = [output_dir / "graph" / "Gr.fst", output_dir / "Gr.fst"]
    gr = next((p for p in candidates if p.exists()), None)
    if not gr:
        raise RuntimeError("Gr.fst introuvable dans le modèle Vosk; ce modèle n'est peut-être pas adaptable ainsi.")
    words_candidates = [output_dir / "graph" / "words.txt", output_dir / "words.txt"]
    words = next((p for p in words_candidates if p.exists()), None)

    env = _training_runtime_env()
    if words is None:
        words = output_dir / "graph" / "words.txt"
        words.parent.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                [fstsymbols, f"--save_osymbols={words}", str(gr)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                env=env,
            )
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip()
            raise RuntimeError(
                "Impossible d'extraire words.txt depuis Gr.fst. "
                "Configurez une toolchain OpenFST compatible NGramFst "
                "(STTLOOP_OPENFST_BIN_DIR, STTLOOP_OPENFST_LIB_DIRS, "
                "STTLOOP_OPENFST_NGRAM_LIB)." + (f" Détail: {detail}" if detail else "")
            ) from exc
        if not words.exists():
            raise RuntimeError("fstsymbols n'a pas produit graph/words.txt")

    oov_report = export_dir / "oov.txt"
    _write_oov_report(text, words, oov_report)

    cmd = " | ".join([
        f"{shlex.quote(farcompilestrings)} --fst_type=vector --symbols={shlex.quote(str(words))} --unknown_symbol={shlex.quote('[unk]')} --keep_symbols {shlex.quote(str(text))}",
        shlex.quote(ngramcount),
        shlex.quote(ngrammake),
        f"{shlex.quote(fstconvert)} --fst_type=ngram",
    ])
    new_gr = gr.with_suffix(".new.fst")
    with new_gr.open("wb") as fh:
        try:
            subprocess.run(["bash", "-o", "pipefail", "-c", cmd], stdout=fh, check=True, env=env)
        except subprocess.CalledProcessError as exc:
            new_gr.unlink(missing_ok=True)
            raise RuntimeError(
                "Échec de génération du Gr.fst adapté. Vérifiez que les outils "
                "OpenFST/OpenGRM utilisent la même ABI et que libfstngram est chargée."
            ) from exc
    backup = gr.with_suffix(".original.fst")
    shutil.copy2(gr, backup)
    new_gr.replace(gr)
    return output_dir


def run_external_training(command: str, export_dir: Path, workspace: Path) -> int:
    rendered = command.format(export_dir=shlex.quote(str(export_dir)), workspace=shlex.quote(str(workspace)))
    return subprocess.call(["bash", "-lc", rendered])


@dataclass(slots=True)
class AutoTrainResult:
    trained: bool
    current_gold: int
    previous_gold: int
    new_gold: int
    threshold: int
    model: Path | None = None
    latest: Path | None = None
    export_dir: Path | None = None
    message: str = ""


def _gold_count(settings: Settings) -> int:
    with db(settings.db_path) as con:
        return int(con.execute(
            "SELECT count(*) FROM segments WHERE review_status IN ('validated','corrected') AND human_text IS NOT NULL"
        ).fetchone()[0])


def _last_successful_gold(settings: Settings) -> int:
    with db(settings.db_path) as con:
        row = con.execute(
            "SELECT gold_count FROM training_runs WHERE status='ok' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return int(row[0]) if row else 0


def _validate_vosk_model(path: Path) -> None:
    required = [path / "am", path / "conf", path / "graph"]
    missing = [str(p.name) for p in required if not p.exists()]
    gr = (path / "graph" / "Gr.fst")
    words = (path / "graph" / "words.txt")
    if not gr.exists():
        missing.append("graph/Gr.fst")
    if not words.exists():
        missing.append("graph/words.txt")
    if missing:
        raise RuntimeError("Modèle Vosk produit incomplet: " + ", ".join(missing))

    # Validation native si vosk est déjà installé; sinon la validation structurelle suffit.
    try:
        import vosk  # type: ignore
    except Exception:
        return
    model = vosk.Model(str(path))
    del model


def _atomic_latest(models_root: Path, model_dir: Path) -> Path:
    latest = models_root / "latest"
    models_root.mkdir(parents=True, exist_ok=True)
    if latest.exists() and not latest.is_symlink():
        raise RuntimeError(f"{latest} existe et n'est pas un lien symbolique")
    tmp = models_root / f".latest.tmp-{os.getpid()}"
    try:
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink()
        # Les modèles générés vivent dans models_root, donc lien relatif portable.
        tmp.symlink_to(model_dir.name, target_is_directory=True)
        os.replace(tmp, latest)
    finally:
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink()
    return latest


def _unique_model_dir(models_root: Path, gold_count: int) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = models_root / f"vosk-fr-{stamp}-gold{gold_count:06d}"
    if not base.exists():
        return base
    for i in range(1, 100):
        p = models_root / f"{base.name}-{i:02d}"
        if not p.exists():
            return p
    raise RuntimeError("Impossible de trouver un nom de modèle libre")


def train_if_needed(
    settings: Settings,
    *,
    threshold: int | None = None,
    force: bool = False,
    include_silver: bool | None = None,
) -> AutoTrainResult:
    """Produit un nouveau modèle LM Vosk si assez de nouveaux GOLD sont disponibles.

    Le seuil est compté depuis le dernier entraînement réussi. `latest` n'est modifié
    qu'après adaptation + validation réussies. En cas d'échec, le modèle précédent reste actif.
    """
    threshold = max(1, int(threshold or settings.train_min_new_gold))
    include_silver = settings.train_include_silver if include_silver is None else include_silver
    current_gold = _gold_count(settings)
    previous_gold = _last_successful_gold(settings)
    new_gold = max(0, current_gold - previous_gold)

    if not force and new_gold < threshold:
        return AutoTrainResult(
            trained=False,
            current_gold=current_gold,
            previous_gold=previous_gold,
            new_gold=new_gold,
            threshold=threshold,
            message=f"Pas d'entraînement: {new_gold}/{threshold} nouveaux GOLD",
        )

    source_model = settings.train_base_model
    if source_model is None:
        raise RuntimeError("STTLOOP_TRAIN_BASE_MODEL ou STTLOOP_VOSK_MODEL doit pointer vers un modèle Vosk source")
    source_model = source_model.resolve()
    if not source_model.is_dir():
        raise RuntimeError(f"Modèle Vosk source introuvable: {source_model}")

    models_root = settings.train_models_root
    models_root.mkdir(parents=True, exist_ok=True)
    lock_path = settings.workspace / ".train.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fh = lock_path.open("a+")
    try:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Un entraînement sttloop est déjà en cours") from exc

        # Recalcule sous verrou pour éviter deux entraînements successifs sur le même lot.
        current_gold = _gold_count(settings)
        previous_gold = _last_successful_gold(settings)
        new_gold = max(0, current_gold - previous_gold)
        if not force and new_gold < threshold:
            return AutoTrainResult(False, current_gold, previous_gold, new_gold, threshold, message=f"Pas d'entraînement: {new_gold}/{threshold} nouveaux GOLD")

        export_name = f"auto-train-gold{current_gold:06d}"
        model_dir = _unique_model_dir(models_root, current_gold)
        with db(settings.db_path) as con:
            cur = con.execute(
                """INSERT INTO training_runs(status,gold_count,new_gold_count,threshold,include_silver,source_model,output_model)
                   VALUES('running',?,?,?,?,?,?)""",
                (current_gold, new_gold, threshold, int(include_silver), str(source_model), str(model_dir)),
            )
            run_id = int(cur.lastrowid)

        export_dir: Path | None = None
        try:
            export_dir, _ = export_kaldi(settings, export_name, include_silver=include_silver)
            with db(settings.db_path) as con:
                con.execute("UPDATE training_runs SET export_path=? WHERE id=?", (str(export_dir), run_id))
            adapt_vosk_lm(export_dir, source_model, model_dir)
            _validate_vosk_model(model_dir)
            latest = _atomic_latest(models_root, model_dir)
            with db(settings.db_path) as con:
                con.execute(
                    "UPDATE training_runs SET status='ok',finished_at=CURRENT_TIMESTAMP,latest_path=? WHERE id=?",
                    (str(latest), run_id),
                )
            return AutoTrainResult(
                trained=True,
                current_gold=current_gold,
                previous_gold=previous_gold,
                new_gold=new_gold,
                threshold=threshold,
                model=model_dir,
                latest=latest,
                export_dir=export_dir,
                message="Nouveau modèle produit",
            )
        except Exception as exc:
            if model_dir.exists():
                shutil.rmtree(model_dir, ignore_errors=True)
            with db(settings.db_path) as con:
                con.execute(
                    "UPDATE training_runs SET status='error',finished_at=CURRENT_TIMESTAMP,error=? WHERE id=?",
                    (repr(exc), run_id),
                )
            raise
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fh.close()
