from __future__ import annotations

from pathlib import Path
from typing import Callable

from .util import default_install_root

def register_runtime_commands(sub, _add_common: Callable) -> None:
    for name, help_text in [
        ("doctor", "Vérifier l'environnement technique"),
        ("audio-list", "Lister microphones, sorties et monitors"),
        ("streams", "Afficher les flux clients ouverts et les cibles de capture proposées"),
        ("status", "État du daemon, des sources et de la file"),
        ("provider-status", "Tester le provider configuré"),
    ]:
        p = sub.add_parser(name, help=help_text); _add_common(p)

    run_p = sub.add_parser("run", help="Lancer le daemon continu au premier plan"); _add_common(run_p)
    api_p = sub.add_parser("api-serve", help="Servir l'API de supervision locale"); _add_common(api_p)
    apib = sub.add_parser("api-benchmark", help="Benchmark reproductible des endpoints API chauds"); _add_common(apib)
    apib.add_argument("--iterations", type=int, default=25)
    apib.add_argument("--warmup", type=int, default=3)
    apib.add_argument("--endpoint", action="append", dest="api_endpoints")
    apib.add_argument("--session-id", type=int, help="Ajoute transcript complet vs première page (limit=200) au benchmark")

    for name in ["start", "stop", "restart", "enable", "disable"]:
        sub.add_parser(name, help=f"{name.capitalize()} les services utilisateur Ambient")
    for name in ["daemon-start", "daemon-stop", "daemon-restart", "api-start", "api-stop", "api-restart"]:
        sub.add_parser(name, help=f"Piloter uniquement le composant {name.split('-')[0]}")
    logs = sub.add_parser("logs", help="Suivre les logs systemd")
    logs.add_argument("--lines", type=int, default=100)

    sub.add_parser("pause", help="Suspendre immédiatement les nouvelles captures")
    sub.add_parser("resume", help="Reprendre les captures")
    sub.add_parser("capture-state", help="État Record et préférence de transcription live")
    record = sub.add_parser("record", help="Activer/désactiver l'enregistrement audio")
    record.add_argument("state", choices=["start", "stop", "on", "off"])
    live = sub.add_parser("live-transcription", help="Activer/désactiver la transcription live persistante")
    live.add_argument("state", choices=["on", "off"])
    sub.add_parser("stt-pause", help="Mode record-only: capture/spool sans aucun appel STT provider")
    sttr = sub.add_parser("stt-resume", help="Reprendre le traitement STT du backlog")
    sttr.add_argument("--force-provider", action="store_true", help="Lever aussi un bloc quota provider avant son échéance")
    sub.add_parser("stt-status", help="État record-only/backend/quota et sélection du STT")
    sttl = sub.add_parser("stt-list", help="Lister les profils/modèles STT sélectionnables"); _add_common(sttl)
    stts = sub.add_parser("stt-set", help="Changer le profil STT live ou batch et le persister"); _add_common(stts)
    stts.add_argument("model_id", help="Identifiant logique retourné par stt-list")
    stts.add_argument("--scope", choices=["live","batch"], default="live")
    sub.add_parser("stt-backends", help="Lister les backends STT et leurs capacités")
    sub.add_parser("stt-routing-status", help="État du routage hybride local/provider")
    rstats = sub.add_parser("stt-routing-stats", help="Statistiques local/provider du routage STT hybride")
    rstats.add_argument("--session", type=int, help="Restreindre à une session")
    rstats.add_argument("--limit", type=int, default=20, help="Nombre d'événements récents")
    hgs = sub.add_parser("stt-hallucination-status", help="État et événements récents du garde anti-hallucination Whisper")
    hgs.add_argument("--session", type=int)
    hgs.add_argument("--limit", type=int, default=20)
    sub.add_parser("capture-sources", help="Lister les sources et leur sélection effective")
    css = sub.add_parser("capture-source-set", help="Activer/désactiver explicitement une source de capture")
    css.add_argument("key")
    css.add_argument("state", choices=["on","off","true","false","1","0"])
    sub.add_parser("diarization-status", help="État du backend de diarisation externe")
    sub.add_parser("diarization-backends", help="Lister les backends de diarisation locale")
    swinstall = sub.add_parser("stt-whisper-install", help="Installer explicitement faster-whisper dans le venv Ambient")
    swinstall.add_argument("--upgrade", action="store_true")
    swinstall.add_argument("--dry-run", action="store_true")
    swmodel = sub.add_parser("stt-whisper-model-install", help="Télécharger un modèle faster-whisper local sans remplacer les autres")
    _add_common(swmodel)
    swmodel.add_argument("model", help="Alias faster-whisper, ex. small ou large-v3-turbo")
    swmodel.add_argument("--output-dir", type=Path)
    swmodel.add_argument("--dry-run", action="store_true")

    key = sub.add_parser("configure-key", help="Enregistrer la clé du provider pour le service systemd")
    key.add_argument("--provider", default="main")
    key.add_argument("--from-env", action="store_true", help="Lire la variable api_key_env configurée")
    key.add_argument("--config", type=Path, help="Fichier TOML de configuration")

def register_audio_stt_commands(sub, _add_common: Callable) -> None:
    capture = sub.add_parser("capture-probe", help="Capturer quelques secondes depuis une source"); _add_common(capture)
    capture.add_argument("--kind", choices=["microphone", "system-monitor"], default="microphone")
    capture.add_argument("--source"); capture.add_argument("--seconds", type=float, default=8)
    capture.add_argument("--output", type=Path); capture.add_argument("--backend", choices=["auto", "ffmpeg-pulse", "pw-record"], default="auto")

    dual = sub.add_parser("dual-capture-probe", help="Capturer simultanément micro et sortie système"); _add_common(dual)
    dual.add_argument("--microphone"); dual.add_argument("--system-monitor"); dual.add_argument("--seconds", type=float, default=10); dual.add_argument("--output-dir", type=Path)

    ip = sub.add_parser("import-probe", help="Inspecter/normaliser un enregistrement externe"); _add_common(ip)
    ip.add_argument("audio", type=Path); ip.add_argument("--keep-normalized", type=Path)

    imp = sub.add_parser("import", help="Importer, diariser, transcrire et stocker un enregistrement"); _add_common(imp)
    imp.add_argument("audio", type=Path); imp.add_argument("--title"); imp.add_argument("--recorded-at")

    models = sub.add_parser("models", help="Lister les modèles utiles du provider"); _add_common(models); models.add_argument("--provider", default=None)
    stt = sub.add_parser("transcribe", help="Transcrire directement un WAV/MP3 avec le backend STT sélectionné"); _add_common(stt)
    stt.add_argument("audio", type=Path); stt.add_argument("--response-format", choices=["json","text","verbose_json","diarized_json","srt","vtt"]); stt.add_argument("--output", type=Path)
    cmpstt = sub.add_parser("stt-compare", help="Comparer tous les modèles STT configurés sur le même audio"); _add_common(cmpstt)
    cmpstt.add_argument("audio", type=Path)
    cmpstt.add_argument("--target", action="append", dest="targets", help="ID de cible à inclure; répétable. Par défaut: toutes")
    cmpstt.add_argument("--reference", type=Path, help="Transcript humain de référence pour WER/CER")
    cmpstt.add_argument("--runs", type=int, default=1, help="Nombre de mesures par modèle (1..5)")
    cmpstt.add_argument("--warmup", action="store_true", help="Faire une inférence d'échauffement non chronométrée")
    cmpstt.add_argument("--output", type=Path)
    sub.add_parser("stt-comparison-targets", help="Lister tous les modèles STT configurés")
    refbench = sub.add_parser("reference-benchmark", help="Chercher un extrait SUMM-RE de référence et benchmarker tous les STT + diarisation"); _add_common(refbench)
    refbench.add_argument("--work-dir", type=Path, default=Path.cwd() / "ambient-reference-benchmark")
    refbench.add_argument("--output", type=Path, help="Rapport JSON; défaut: <work-dir>/benchmark.json")
    refbench.add_argument("--duration", type=float, default=30.0)
    refbench.add_argument("--speakers", type=int, default=4)
    refbench.add_argument("--meeting", help="Réunion SUMM-RE précise, sinon sélection automatique")
    refbench.add_argument("--start", type=float, help="Offset source en secondes; nécessite idéalement --meeting")
    refbench.add_argument("--selection", choices=["balanced", "diarization"], default="balanced")
    refbench.add_argument("--runs", type=int, default=1, help="Nombre de mesures par STT (1..5)")
    refbench.add_argument("--warmup", action="store_true")
    refbench.add_argument("--samples", type=int, default=1, help="Nombre de fenêtres indépendantes à agréger (1..20)")
    refbench.add_argument("--target", action="append", dest="targets", help="ID de cible STT à inclure; répétable. Par défaut: toutes")
    diar = sub.add_parser("diarize", help="Diariser directement un WAV avec le backend de diarisation sélectionné"); _add_common(diar)
    diar.add_argument("audio", type=Path); diar.add_argument("--output", type=Path)

def register_data_speaker_commands(sub, _add_common: Callable) -> None:
    database = sub.add_parser("db-init", help="Initialiser/migrer SQLite/FTS5"); _add_common(database); database.add_argument("--path", type=Path)
    reset = sub.add_parser("reset-data", help="Supprimer sessions, transcripts, interlocuteurs, jobs et samples audio")
    reset.add_argument("--yes", action="store_true", help="Confirmer sans prompt interactif")
    reset.add_argument("--config", type=Path, help="Fichier TOML de configuration")
    rstat = sub.add_parser("audio-retention-status", help="État de la rétention audio persistante"); _add_common(rstat); rstat.add_argument("--session", type=int)
    retain = sub.add_parser("session-audio-retain", help="Protéger l'audio retenu d'une session"); _add_common(retain); retain.add_argument("session_id", type=int)
    release = sub.add_parser("session-audio-release", help="Libérer une session de la protection de rétention"); _add_common(release); release.add_argument("session_id", type=int); release.add_argument("--purge-now", action="store_true")
    ststat = sub.add_parser("storage-status", help="Afficher les emplacements persistants et leur taille"); _add_common(ststat)
    stmig = sub.add_parser("storage-migrate", help="Déplacer toutes les données persistantes vers une nouvelle racine"); _add_common(stmig); stmig.add_argument("target", type=Path); stmig.add_argument("--dry-run", action="store_true"); stmig.add_argument("--yes", action="store_true"); stmig.add_argument("--remove-source", action="store_true")
    sessions = sub.add_parser("sessions", help="Lister les sessions"); _add_common(sessions); sessions.add_argument("--limit", type=int, default=50)
    astats = sub.add_parser("asr-stats", help="Métriques de qualité/latence du découpage ASR V1.7+"); _add_common(astats); astats.add_argument("--session", type=int)
    metrics = sub.add_parser("metrics", help="Métriques globales capture/STT/backlog/sessions/speakers"); _add_common(metrics)
    endurance = sub.add_parser("endurance-report", help="Rapport sur une fenêtre récente sans attendre en temps réel"); _add_common(endurance); endurance.add_argument("--hours", type=float, default=2.0)
    show = sub.add_parser("session-show", help="Afficher une session et sa transcription"); _add_common(show); show.add_argument("session_id", type=int)
    rename = sub.add_parser("session-rename", help="Renommer une session"); rename.add_argument("session_id", type=int); rename.add_argument("title")
    search = sub.add_parser("search", help="Recherche plein texte"); _add_common(search); search.add_argument("query"); search.add_argument("--limit", type=int, default=50)
    alias = sub.add_parser("speaker-set", help="Nommer un locuteur de session (S1, S2...) ou un label brut chunk_N:SPEAKER_XX"); alias.add_argument("session_id", type=int); alias.add_argument("speaker"); alias.add_argument("name")
    smap = sub.add_parser("speaker-map", help="Afficher les clusters de locuteurs et leurs labels bruts"); _add_common(smap); smap.add_argument("session_id", type=int)
    sreconcile = sub.add_parser("speaker-reconcile", help="Recalculer les rapprochements de locuteurs d'une session"); _add_common(sreconcile); sreconcile.add_argument("session_id", type=int)
    refine = sub.add_parser("refine-session", help="Raffiner uniquement les segments nouveaux/modifiés d'une session"); _add_common(refine); refine.add_argument("session_id", type=int); refine.add_argument("--force", action="store_true", help="Retraiter tous les segments, même déjà à jour")
    sprofiles = sub.add_parser("speakers", help="Lister les profils vocaux globaux"); _add_common(sprofiles)
    spshow = sub.add_parser("speaker-show", help="Afficher un profil vocal global"); _add_common(spshow); spshow.add_argument("profile_id", type=int)
    spname = sub.add_parser("speaker-name", help="Nommer/confirmer un profil vocal global"); spname.add_argument("profile_id", type=int); spname.add_argument("name")
    spmerge = sub.add_parser("speaker-merge", help="Fusionner un profil source dans un profil cible (réversible)"); spmerge.add_argument("source_profile_id", type=int); spmerge.add_argument("target_profile_id", type=int)
    spsplit = sub.add_parser("speaker-split", help="Extraire un speaker de session vers un nouveau profil (réversible)"); spsplit.add_argument("profile_id", type=int); spsplit.add_argument("session_id", type=int); spsplit.add_argument("speaker_cluster"); spsplit.add_argument("--name")
    spops = sub.add_parser("speaker-ops", help="Lister l'audit des merge/split speakers"); _add_common(spops); spops.add_argument("--profile", type=int); spops.add_argument("--limit", type=int, default=100)
    spundo = sub.add_parser("speaker-undo", help="Annuler une opération speaker réversible"); spundo.add_argument("operation_id")
    spsi = sub.add_parser("speaker-suggest-identities", help="Suggestions LLM non automatiques pour identifier les speakers d'une session"); _add_common(spsi); spsi.add_argument("session_id", type=int); spsi.add_argument("--prompt-file", type=Path)
    splsi = sub.add_parser("speaker-identity-suggestions", help="Lister les suggestions d'identité déjà calculées"); _add_common(splsi); splsi.add_argument("session_id", type=int)
    sprm = sub.add_parser("speaker-rematch-session", help="Recalculer les suggestions acoustiques d'une session après corrections humaines"); _add_common(sprm); sprm.add_argument("session_id", type=int); sprm.add_argument("--dry-run", action="store_true"); sprm.add_argument("--threshold", type=float, default=0.90); sprm.add_argument("--min-margin", type=float, default=0.015)
    sprmall = sub.add_parser("speaker-rematch-unresolved", help="Recalculer les suggestions pour toutes les sessions unresolved"); _add_common(sprmall); sprmall.add_argument("--dry-run", action="store_true"); sprmall.add_argument("--threshold", type=float, default=0.90); sprmall.add_argument("--min-margin", type=float, default=0.015)
    sprml = sub.add_parser("speaker-rematch-suggestions", help="Lister les suggestions de rematching d'une session"); _add_common(sprml); sprml.add_argument("session_id", type=int); sprml.add_argument("--all", action="store_true")
    spra = sub.add_parser("speaker-rematch-accept", help="Accepter une suggestion de rematching"); _add_common(spra); spra.add_argument("session_id", type=int); spra.add_argument("suggestion_id", type=int)
    sprr = sub.add_parser("speaker-rematch-reject", help="Rejeter une suggestion et mémoriser la contrainte négative"); _add_common(sprr); sprr.add_argument("session_id", type=int); sprr.add_argument("suggestion_id", type=int)
    sppr = sub.add_parser("speaker-prune-legacy", help="Nettoyer les anciens profils inconnus parasites"); _add_common(sppr); sppr.add_argument("--ids", help="IDs séparés par des virgules"); sppr.add_argument("--dry-run", action="store_true"); sppr.add_argument("--yes", action="store_true")
    sprstatus = sub.add_parser("speaker-recognition-status", help="État des moteurs/embeddings/calibrations speaker"); _add_common(sprstatus)
    sprinstall = sub.add_parser("speaker-neural-install", help="Installer explicitement speakeronnx dans le venv persistant Ambient"); sprinstall.add_argument("--upgrade", action="store_true"); sprinstall.add_argument("--dry-run", action="store_true")
    sprenv = sub.add_parser("python-env-status", help="Afficher l'environnement Python/venv utilisé par Ambient")
    sprbench = sub.add_parser("speaker-benchmark", help="Benchmarker/calibrer un modèle speaker sur les profils confirmés"); _add_common(sprbench); sprbench.add_argument("--model", default=None); sprbench.add_argument("--no-persist", action="store_true")
    spridx = sub.add_parser("speaker-neural-reindex", help="Recalculer des embeddings neuraux depuis les samples audio persistants"); _add_common(spridx); spridx.add_argument("--model", default=None); spridx.add_argument("--dry-run", action="store_true"); spridx.add_argument("--limit", type=int, default=500); spridx.add_argument("--allow-download", action="store_true")
    segsplit = sub.add_parser("segment-split", help="Scinder manuellement un segment multi-speaker depuis un JSON de parts"); _add_common(segsplit); segsplit.add_argument("segment_id", type=int); segsplit.add_argument("--parts-json", type=Path, required=True)
    segundo = sub.add_parser("segment-split-undo", help="Annuler un split manuel de segment"); _add_common(segundo); segundo.add_argument("operation_id")
    segops = sub.add_parser("segment-splits", help="Lister les splits manuels d'une session"); _add_common(segops); segops.add_argument("session_id", type=int)

def register_content_batch_release_commands(sub, _add_common: Callable) -> None:
    attadd = sub.add_parser("attachment-add", help="Attacher un document local à une session"); attadd.add_argument("session_id", type=int); attadd.add_argument("file", type=Path); attadd.add_argument("--kind", default="source_document"); attadd.add_argument("--disabled-for-llm", action="store_true")
    attlist = sub.add_parser("attachments", help="Lister les pièces jointes d'une session"); _add_common(attlist); attlist.add_argument("session_id", type=int)
    atten = sub.add_parser("attachment-enable", help="Activer/désactiver une PJ pour les prompts LLM"); atten.add_argument("attachment_id", type=int); atten.add_argument("enabled", choices=["true","false"])
    attrm = sub.add_parser("attachment-remove", help="Supprimer une pièce jointe"); attrm.add_argument("attachment_id", type=int)

    render = sub.add_parser("render-session", help="Générer un document Markdown assisté par LLM"); _add_common(render); render.add_argument("session_id", type=int); render.add_argument("--mode", choices=["conversation","summary"], required=True); render.add_argument("--prompt-file", type=Path); render.add_argument("--force", action="store_true"); render.add_argument("--output", type=Path)
    docs = sub.add_parser("session-documents", help="Lister les documents Markdown générés"); _add_common(docs); docs.add_argument("session_id", type=int)
    bstat = sub.add_parser("batch-status", help="État du mode batch nocturne et de sa file"); _add_common(bstat)
    benq = sub.add_parser("batch-enqueue", help="Mettre des sessions fermées en file de transcription batch"); _add_common(benq)
    benq.add_argument("--all", action="store_true", help="Toutes les sessions fermées avec audio disponible")
    benq.add_argument("--session", type=int, action="append", dest="batch_sessions", help="Session à mettre en file (répétable)")
    benq.add_argument("--force", action="store_true", help="Créer une nouvelle version même si cette config a déjà été traitée")
    bdel = sub.add_parser("batch-delete", help="Supprimer un job batch encore en attente"); _add_common(bdel); bdel.add_argument("batch_id")
    brun = sub.add_parser("batch-run-now", help="Lancer immédiatement un batch ponctuel hors scheduler"); _add_common(brun)
    brun.add_argument("--session", type=int, required=True)
    brun.add_argument("--force-new-version", action="store_true")
    bcancel = sub.add_parser("batch-cancel", help="Annuler un batch pending ou arrêter un batch running"); _add_common(bcancel)
    bcancel.add_argument("--job", required=True, dest="batch_id")
    bcmp = sub.add_parser("batch-compare", help="Comparer une transcription batch à la transcription live courante"); _add_common(bcmp); bcmp.add_argument("batch_id")
    bprom = sub.add_parser("batch-promote", help="Promouvoir explicitement un batch en nouvelle révision live"); _add_common(bprom); bprom.add_argument("batch_id"); bprom.add_argument("--dry-run", action="store_true")
    bprune = sub.add_parser("batch-checkpoints-prune", help="Nettoyer les checkpoints de batchs déjà terminés par petits lots"); _add_common(bprune)
    bprune.add_argument("--limit", type=int, default=10, help="Nombre maximal de checkpoints supprimés par transaction")
    bprune.add_argument("--dry-run", action="store_true")
    bprune.add_argument("--all", action="store_true", help="Répéter les petits lots jusqu'à épuisement")

    verify = sub.add_parser("verify", help="Exécuter le protocole de validation technique"); _add_common(verify)
    verify.add_argument("--capture-seconds", type=float, default=0); verify.add_argument("--microphone"); verify.add_argument("--system-monitor")
    verify.add_argument("--import-audio", type=Path); verify.add_argument("--provider-audio", type=Path); verify.add_argument("--retain-capture-dir", type=Path); verify.add_argument("--report", type=Path)

    supervise = sub.add_parser("supervise", help="Journaliser les changements bruts du graphe PipeWire"); _add_common(supervise)
    supervise.add_argument("--log", type=Path); supervise.add_argument("--max-seconds", type=float)

    update = sub.add_parser("self-update", help="Mettre à jour depuis un ZIP téléchargé")
    update.add_argument("zip", type=Path); update.add_argument("--sha256"); update.add_argument("--allow-downgrade", action="store_true"); update.add_argument("--allow-reinstall", action="store_true")
    update.add_argument("--install-root", type=Path, default=default_install_root()); update.add_argument("--no-restart", action="store_true")

    ui_install = sub.add_parser("ui-install", help="Installer atomiquement un build frontend statique")
    ui_install.add_argument("zip", type=Path); ui_install.add_argument("--sha256"); ui_install.add_argument("--allow-reinstall", action="store_true")
    sub.add_parser("ui-status", help="Afficher la release UI actuellement servie")

    contract = sub.add_parser("contract-release", help="Générer le bundle de contrat API courant")
    contract.add_argument("--output", type=Path)

    sub.add_parser("config-path", help="Afficher le chemin de configuration")

COMMAND_REGISTRARS = (
    register_runtime_commands,
    register_audio_stt_commands,
    register_data_speaker_commands,
    register_content_batch_release_commands,
)
