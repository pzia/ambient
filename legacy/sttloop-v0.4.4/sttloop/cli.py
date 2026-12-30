from __future__ import annotations

import json
from pathlib import Path
import shutil
import typer
from rich import print
from rich.table import Table

from . import __version__
from .teacher_api import list_models, quota_usage
from .adjudicator_api import quota_usage as adjudicator_quota_usage
from .adjudicator import adjudicate_review
from .config import load_settings
from .db import db
from .corpus import archive_pending, archive_stats
from .exporter import export_kaldi
from .pipeline import analyze_local, cycle as run_cycle, evaluate_student, pick_review, requeue_retryable_teacher_errors, scan as run_scan, teacher as run_teacher
from .training import adapt_vosk_lm, run_external_training, train_if_needed
from .updater import self_update as do_self_update
from .webapp import make_app
from .runner import AlreadyRunning, run_supervised

app = typer.Typer(help="Boucle active-learning STT: local Whisper -> professeur API -> validation humaine -> Vosk/Kaldi.")


def settings(workspace: str | None = None, root: str | None = None):
    return load_settings(workspace, root)

@app.command()
def init(workspace: str = typer.Option("./sttloop-work"), root: str = typer.Option("./audio")):
    s = settings(workspace, root)
    s.workspace.mkdir(parents=True, exist_ok=True); s.audio_root.mkdir(parents=True, exist_ok=True)
    with db(s.db_path): pass
    print(f"[green]Initialisé[/green] workspace={s.workspace} audio={s.audio_root}")

@app.command()
def scan(root: str | None = typer.Option(None), workspace: str | None = typer.Option(None)):
    s = settings(workspace, root); a,c=run_scan(s); print(f"Nouveaux={a}, modifiés={c}")

@app.command("local")
def local_cmd(root: str | None = typer.Option(None), workspace: str | None = typer.Option(None), limit_files: int | None = typer.Option(None)):
    s=settings(workspace,root); ok,ko=analyze_local(s,limit_files); print(f"Analysés={ok}, erreurs={ko}")

@app.command()
def teacher(count: int = typer.Option(200, min=1), root: str | None = typer.Option(None), workspace: str | None = typer.Option(None), retry_errors: bool=False):
    s=settings(workspace,root); ok,ko,reason=run_teacher(s,count,retry_errors); print(f"Professeur {s.teacher_provider}: OK={ok}, erreurs={ko}" + (f", arrêt={reason}" if reason else ""))


@app.command("teacher-requeue")
def teacher_requeue(
    all_errors: bool = typer.Option(False, "--all", help="Remet aussi en file les erreurs permanentes (400, réponse vide, etc.)"),
    workspace: str | None = typer.Option(None),
):
    """Remet en file les erreurs professeur retryables des exécutions précédentes."""
    s = settings(workspace, None)
    n = requeue_retryable_teacher_errors(s, all_errors=all_errors)
    print(f"Erreurs professeur remises en file={n}" + (" (toutes)" if all_errors else " (retryables uniquement)"))

@app.command("student")
def student_cmd(force: bool=typer.Option(False), workspace: str | None=typer.Option(None)):
    s=settings(workspace,None)
    if not s.vosk_model: raise typer.BadParameter("STTLOOP_VOSK_MODEL absent")
    if not s.vosk_model.is_dir(): raise typer.BadParameter(f"Modèle Vosk introuvable: {s.vosk_model}")
    ok,ko=evaluate_student(s,force=force); print(f"Vosk évalué={ok}, erreurs={ko}")


@app.command()
def archive(workspace: str | None=typer.Option(None)):
    """Archive durablement tous les segments déjà sélectionnés (migration/audit)."""
    s=settings(workspace,None)
    ok,ko=archive_pending(s,only_available_sources=False)
    stats=archive_stats(s)
    print(f"Archivés maintenant={ok}, erreurs={ko}, total_archivé={stats['archived']}, non_archivé={stats['not_archived']}")
    if ko or stats["not_archived"]:
        raise typer.Exit(2)

@app.command("review-pick")
def review_pick(count: int = typer.Option(50, min=1), workspace: str | None = typer.Option(None)):
    s=settings(workspace,None)
    b=pick_review(s,count)
    print(f"Lot de validation: {b or 'aucun segment disponible'}")
    if b and s.adjudicator_enabled:
        ok,ko,skip,reason=adjudicate_review(s,batch=b,count=count)
        print(f"Arbitre LLM: suggestions={ok}, erreurs={ko}, ignorés={skip}" + (f", arrêt={reason}" if reason else ""))

@app.command("adjudicate")
def adjudicate_cmd(
    count: int = typer.Option(50, min=1),
    batch: int | None = typer.Option(None, help="Lot de review; absent = tous les lots encore en attente"),
    force: bool = typer.Option(False, help="Rejoue aussi les suggestions existantes et les faibles désaccords"),
    workspace: str | None = typer.Option(None),
):
    """Génère des suggestions LLM pour les segments destinés à la validation humaine."""
    s=settings(workspace,None)
    if not s.adjudicator_enabled:
        raise typer.BadParameter("STTLOOP_ADJUDICATOR_ENABLED=false")
    ok,ko,skip,reason=adjudicate_review(s,batch=batch,count=count,force=force)
    print(f"Arbitre LLM: suggestions={ok}, erreurs={ko}, ignorés={skip}" + (f", arrêt={reason}" if reason else ""))

@app.command()
def review(
    batch: int | None = typer.Option(None),
    host: str | None = typer.Option(None, help="Adresse d'écoute (défaut: STTLOOP_REVIEW_HOST)"),
    port: int | None = typer.Option(None, min=1, max=65535, help="Port (défaut: STTLOOP_REVIEW_PORT)"),
    workspace: str | None = typer.Option(None),
):
    import uvicorn
    s = settings(workspace, None)
    listen_host = host or s.review_host
    listen_port = port or s.review_port
    print(f"Ouvrez http://{listen_host}:{listen_port}")
    uvicorn.run(make_app(s, batch), host=listen_host, port=listen_port)

@app.command()
def cycle(teacher_count: int=typer.Option(200), review_count: int=typer.Option(50), root: str | None=typer.Option(None), workspace: str | None=typer.Option(None), limit_files: int | None=typer.Option(None)):
    s=settings(workspace,root); print_json=run_cycle(s,teacher_count,review_count,limit_files); print(json.dumps(print_json,indent=2,ensure_ascii=False))

@app.command("run")
def run_cmd(
    max_minutes: float = typer.Option(0, min=0, help="Durée max; 0 = jusqu'à épuisement du travail"),
    teacher_count: int = typer.Option(500, min=0, help="Budget max de transcriptions API pour cette exécution"),
    teacher_batch: int = typer.Option(25, min=1, help="Taille des vagues API; workers et quotas restent respectés"),
    review_count: int = typer.Option(0, min=0),
    limit_files: int | None = typer.Option(None),
    root: str | None = typer.Option(None),
    workspace: str | None = typer.Option(None),
):
    """Mode cron: Whisper local et API professeur avancent en parallèle, avec reprise."""
    s = settings(workspace, root)
    try:
        result = run_supervised(
            s,
            max_minutes=max_minutes,
            teacher_count=teacher_count,
            teacher_batch=teacher_batch,
            review_count=review_count,
            limit_files=limit_files,
        )
    except AlreadyRunning as e:
        print(f"[yellow]{e}[/yellow]")
        raise typer.Exit(0)
    print(json.dumps(result, indent=2, ensure_ascii=False))


@app.command("quota")
def quota_cmd(workspace: str | None = typer.Option(None)):
    """Affiche les compteurs persistants du professeur pour la minute et le jour UTC."""
    s = settings(workspace, None)
    u = quota_usage(s.db_path, s.teacher_provider, s.teacher_model)
    print(f"provider={s.teacher_provider} model={s.teacher_model}")
    print(f"minute: {u.requests_last_minute}/{s.teacher_rpm or '∞'} requêtes")
    print(f"jour UTC: {u.requests_today}/{s.teacher_rpd or '∞'} requêtes")
    print(f"audio jour UTC: {u.audio_minutes_today:.1f}/{s.teacher_daily_audio_minutes or '∞'} min")

@app.command("adjudicator-quota")
def adjudicator_quota_cmd(workspace: str | None = typer.Option(None)):
    """Affiche les compteurs persistants de l'arbitre LLM."""
    s=settings(workspace,None)
    u=adjudicator_quota_usage(s.db_path,s.adjudicator_provider,s.adjudicator_model)
    print(f"provider={s.adjudicator_provider} model={s.adjudicator_model} enabled={s.adjudicator_enabled}")
    print(f"minute: {u.requests_last_minute}/{s.adjudicator_rpm or '∞'} requêtes")
    print(f"jour UTC: {u.requests_today}/{s.adjudicator_rpd or '∞'} requêtes")


@app.command()
def export(name: str=typer.Option("latest"), gold_only: bool=False, workspace: str | None=typer.Option(None)):
    s=settings(workspace,None); p,n=export_kaldi(s,name,include_silver=not gold_only); print(f"Export {p} : {n} segments")

@app.command("train-lm")
def train_lm(export_name: str=typer.Option("latest"), model_dir: Path=typer.Option(...), output_dir: Path=typer.Option(...), workspace: str | None=typer.Option(None)):
    s=settings(workspace,None); out=adapt_vosk_lm(s.export_dir/export_name,model_dir.resolve(),output_dir.resolve()); print(f"Modèle LM adapté: {out}")

@app.command("train-external")
def train_external(command: str=typer.Option(...,help="Commande shell; variables {export_dir} et {workspace}"), export_name: str="latest", workspace: str | None=typer.Option(None)):
    s=settings(workspace,None); code=run_external_training(command,s.export_dir/export_name,s.workspace); raise typer.Exit(code)

@app.command("train-if-needed")
def train_if_needed_cmd(
    threshold: int | None = typer.Option(None, min=1, help="Nouveaux GOLD requis; défaut: STTLOOP_TRAIN_MIN_NEW_GOLD"),
    force: bool = typer.Option(False, help="Entraîne même si le seuil n'est pas atteint"),
    gold_only: bool = typer.Option(False, help="N'utilise que GOLD; par défaut GOLD+SILVER selon configuration"),
    workspace: str | None = typer.Option(None),
):
    """Produit un nouveau modèle Vosk versionné quand assez de nouveaux GOLD existent."""
    s=settings(workspace,None)
    r=train_if_needed(s, threshold=threshold, force=force, include_silver=False if gold_only else None)
    print(r.message)
    print(f"GOLD total={r.current_gold}, depuis dernier modèle={r.new_gold}, seuil={r.threshold}")
    if r.trained:
        print(f"Modèle={r.model}")
        print(f"latest={r.latest}")

@app.command()
def models(workspace: str | None=typer.Option(None)):
    s=settings(workspace,None)
    if not s.teacher_api_key: raise typer.BadParameter(f"clé API absente pour provider={s.teacher_provider}")
    print_json=list_models(api_key=s.teacher_api_key,base_url=s.teacher_base_url); print(json.dumps(print_json,indent=2,ensure_ascii=False))

@app.command()
def status(workspace: str | None=typer.Option(None)):
    s=settings(workspace,None)
    with db(s.db_path) as con:
        vals={
            "fichiers_actifs": con.execute("SELECT count(*) FROM audio_files WHERE active=1").fetchone()[0],
            "fichiers_inactifs": con.execute("SELECT count(*) FROM audio_files WHERE active=0").fetchone()[0],
            "segments": con.execute("SELECT count(*) FROM segments").fetchone()[0],
            "clips_archivés": con.execute("SELECT count(*) FROM segments WHERE clip_path IS NOT NULL AND clip_path<>''").fetchone()[0],
            "clips_non_archivés": con.execute("SELECT count(*) FROM segments WHERE clip_path IS NULL OR clip_path=''").fetchone()[0],
            "professeur": con.execute("SELECT count(*) FROM segments WHERE teacher_text IS NOT NULL").fetchone()[0],
            "étudiant_vosk": con.execute("SELECT count(*) FROM segments WHERE student_text IS NOT NULL").fetchone()[0],
            "à_valider": con.execute("SELECT count(*) FROM segments WHERE review_batch IS NOT NULL AND review_status IS NULL").fetchone()[0],
            "gold": con.execute("SELECT count(*) FROM segments WHERE review_status IN ('validated','corrected')").fetchone()[0],
            "suggestions_llm": con.execute("SELECT count(*) FROM segments WHERE adjudicator_text IS NOT NULL").fetchone()[0],
            "erreurs_llm": con.execute("SELECT count(*) FROM segments WHERE adjudicator_error IS NOT NULL").fetchone()[0],
            "erreurs_professeur": con.execute("SELECT count(*) FROM segments WHERE teacher_error IS NOT NULL").fetchone()[0],
            "modèles_produits": con.execute("SELECT count(*) FROM training_runs WHERE status='ok'").fetchone()[0],
            "gold_depuis_modèle": con.execute(
                "SELECT (SELECT count(*) FROM segments WHERE review_status IN ('validated','corrected')) - "
                "COALESCE((SELECT gold_count FROM training_runs WHERE status='ok' ORDER BY id DESC LIMIT 1),0)"
            ).fetchone()[0],
        }
    t=Table("Élément","Nombre"); [t.add_row(k,str(v)) for k,v in vals.items()]; print(t)

@app.command("self-update")
def self_update(url: str | None=typer.Option(None), project_root: Path | None=typer.Option(None)):
    root=(project_root or Path(__file__).resolve().parents[1]).resolve(); s=settings(None,None); print(do_self_update(root,url or s.update_url))

@app.command()
def doctor(workspace: str | None=typer.Option(None)):
    s=settings(workspace,None); missing=[x for x in ("ffmpeg","ffprobe") if not shutil.which(x)]
    print(f"version={__version__}")
    print(f"ffmpeg={'OK' if not missing else 'MANQUANT: '+','.join(missing)}")
    print(f"Professeur={s.teacher_provider} key={'OK' if s.teacher_api_key else 'MANQUANTE'}")
    print(f"API={s.teacher_base_url} modèle={s.teacher_model}")
    print(f"Quotas locaux: RPM={s.teacher_rpm or 'illimité'} RPD={s.teacher_rpd or 'illimité'} audio/jour={s.teacher_daily_audio_minutes or 'illimité'} min workers={s.teacher_workers}")
    print(f"Local={s.local_model} compute={s.local_compute_type}")
    print(f"Arbitre LLM={'activé' if s.adjudicator_enabled else 'désactivé'} provider={s.adjudicator_provider} key={'OK' if s.adjudicator_api_key else 'MANQUANTE'} modèle={s.adjudicator_model}")
    print(f"Arbitre seuil désaccord={s.adjudicator_disagreement_threshold} contexte=±{s.adjudicator_context_neighbors} RPM={s.adjudicator_rpm or 'illimité'} RPD={s.adjudicator_rpd or 'illimité'}")
    vosk_state = "non configuré" if not s.vosk_model else (str(s.vosk_model) if s.vosk_model.is_dir() else f"{s.vosk_model} (absent)")
    print(f"Vosk student={vosk_state}")
    print(f"Auto-train: seuil={s.train_min_new_gold} base={s.train_base_model or 'non configurée'} modèles={s.train_models_root} silver={'oui' if s.train_include_silver else 'non'}")
    print(f"Source audio={s.audio_root}")
    print(f"Corpus durable={s.corpus_clips}")

if __name__ == "__main__": app()
