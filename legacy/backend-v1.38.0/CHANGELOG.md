## 1.38.0

- API 1.29.0 / SQLite v25.
- Génération `summary` / `conversation` via jobs persistants asynchrones, retries et reprise après redémarrage.
- Post-traitement batch : création automatique des documents manquants après transcript final.
- Correctif croissance SQLite : purge transactionnelle des checkpoints batch lors du passage à `completed`; `cluster_state_json` n'est plus conservé après finalisation.

## 1.37.0

- API 1.28.0 / SQLite v24.
- CCR-059 : externalisation atomique des documents vers une arborescence configurable ; annule/remplace et conservation après suppression de session.
- CCR-060 : transcript batch brut toujours conservé, nettoyage LLM automatique par blocs avec retry/reprise, contexte documentaire et affichage optionnel des locuteurs.
- CCR-061 : une interruption réelle de capture >= `session_idle_close_seconds`, y compris suspend/hibernate, clôture la session avant reprise.
- CCR-062 : `reference-benchmark` accepte `--target` répétable.

## 1.36.1

- API 1.27.0 / SQLite v23 inchangés.
- Hotfix providers OpenAI-compatible : transport HTTP/1.1 keep-alive explicite pour éviter la fermeture sans réponse de serveurs embarqués tels qu’OlliteRT sur `/v1/audio/transcriptions`.
- `RemoteDisconnected`, resets/aborts de connexion et broken pipes sont désormais classés comme erreurs réseau transitoires et passent par le circuit-breaker.
- Tests de régression : serveur HTTP refusant `Connection: close` et classification des déconnexions distantes.

## 1.36.0

- API 1.27.0 / SQLite v23 inchangé.
- CCR-058 : export Markdown brut du transcript via `GET /api/v1/sessions/{session_id}/transcript.md`, sans LLM ni persistance ; `timestamps=false` masque les repères temporels.
- Documents LLM : `documents.provider` vide hérite désormais réellement de `refinement.provider`, supprimant le couplage implicite au provider historique `main`.

## 1.35.2

- API 1.26.0 / SQLite v23 inchangés.
- Hotfix Vosk + diarisation : reconstruction robuste des `words[]` pour conserver les espaces avec les mots nus Vosk sans casser les tokens à whitespace incorporé de Whisper.
- Deux tests de régression couvrent la séparation multi-speaker Vosk et la convention historique faster-whisper.

## 1.35.1

- API 1.26.0 / SQLite v23 inchangés.
- Hotfix capture : `ManagedCapture` redevient une dataclass instanciable ; la découverte des sources peut réellement ouvrir les workers ffmpeg.
- Régression couverte par un test qui traverse `CaptureManager._start()` et vérifie `stream_opens` / l'enregistrement du worker.
- Hotfix Vosk : le catalogue/backend `local_vosk` utilise `speech.local_vosk.model_path` lorsque Whisper (ou un autre backend) reste sélectionné, au lieu d'hériter de `speech.model`.

## 1.35.0

- API 1.26.0 / SQLite v23 inchangé.
- CCR-056 : `recording_enabled` devient durable dans SQLite ; un restart/crash/reboot restaure exactement Record et la préférence Live avant la reprise de capture.
- CCR-057 : nouveau backend STT `local_vosk`, dépendance optionnelle, sélectionnable live/batch et intégré aux comparaisons/benchmarks existants.
- Les entrées non PCM16 mono 16 kHz sont normalisées temporairement via ffmpeg pour Vosk.

## 1.34.0

- API 1.25.0 / SQLite v23.
- CCR-055 : progression batch persistée par chunks, secondes traitées/restantes et ETA backend ; la reprise conserve les checkpoints et ne retranscrit pas les chunks terminés.
- CCR-051 : `daemon.py` devient composition root/façade ; capture, sessions, processing et batch sont séparés par domaine.
- CCR-052 : primitives WAV communes et types/vecteurs speaker neutres ; suppression du cycle `voiceprints <-> speaker_neural`.
- CCR-053 : déclarations CLI regroupées par domaine, tests de maintenabilité par domaine et architecture documentée comme état courant.

## 1.33.0

- API 1.24.0 / SQLite v22.
- CCR-054 : reprise batch sûre et idempotente après restart, sans duplication automatique.
- CCR-048 : garde-fous maintenabilité/architecture.
- CCR-049 : extraction du schéma/migrations et primitives DB vers `persistence/`.
- CCR-050 : extraction des familles runtime, STT/diarisation et batch vers `api_routes/`.

# Changelog

## 1.32.0

- API 1.23.0 / SQLite v21 inchangé.
- CCR-047 résolu : politiques `Cache-Control` par famille, `ETag` forts et `304 Not Modified` pour les GET revalidables.
- `/storage` et les catalogues utilisent des TTL courts ; runtime/mutations restent `no-store`.
- CORS expose `ETag` et autorise `If-None-Match`.

## 1.31.0

- API 1.22.0 / SQLite v21 inchangé.
- CCR-046 résolu : pagination cursor-based du transcript, pagination réelle des historiques croissants, listes batch légères (`include_content=false`).
- `api-benchmark --session-id` compare transcript complet et première page pour mesurer latence et poids des sessions longues.

## 1.30.0

- API 1.21.0 / SQLite v21.
- CCR-040 à CCR-045 résolus.

# 1.29.0 / API 1.20.0

- CCR-038 : split/merge non destructif de sessions fermées, dry-run, traitement média backend et audit structurel.
- Les documents/PJ/batchs historiques restent sur les sources ; les labels speaker locaux sont remappés sans fusion par nom.
- CCR-039 : reset global speaker `acoustic|full` avec frontière `learning_generation`; les anciennes preuves ne sont pas réinjectées par un reindex standard.
- SQLite **v20**, migration additive depuis v19 ; API **1.20.0** additive.

# 1.28.0 / API 1.19.0

- CCR-036 : sélection persistante du profil STT via `stt-list`, `stt-set --scope live|batch`, `GET /api/v1/stt`, `GET /api/v1/stt/models` et `PATCH /api/v1/stt`.
- Les scopes live et batch restent indépendants ; l'UI sélectionne un `model_id` découvert, jamais un chemin local arbitraire.
- Le statut STT peut signaler un restart encore requis lorsque la configuration persistée diverge du snapshot daemon.
- CCR-037 : `guarded_windows` respecte les garde-fous session live / queue, `unrestricted_windows` les ignore ; `unrestricted` gagne en cas de chevauchement.
- `GET /api/v1/batch/status.schedule` expose plages, `active_mode`, `block_reason` et compatibilité de la clé historique `windows`.
- SQLite **v19** inchangé ; API **1.19.0** additive.

# 1.27.0

- CCR-031: batch UI/observabilité, display_name, config_source et suppression pending.
- CCR-032: start/stop/restart pilotent daemon + API, commandes fines ajoutées.
- CCR-033: titrage local best-effort des sessions Sans titre à la completion batch.
- CCR-034: reference-benchmark --samples N avec agrégats médians.
- CCR-035: comparaison et promotion explicite batch vers nouvelle révision live.
- API 1.18.0, SQLite v19 inchangé.

# 1.26.1 / API 1.17.0

- Corrige `reference-benchmark` quand Hugging Face Dataset Viewer `/filter` renvoie une erreur HTTP 500 pour `linagora/SUMM-RE_minutes`.
- Ajoute un fallback automatique paginé via `/rows` sur les splits `test`, `dev`, puis `train`; la référence humaine reste celle de `SUMM-RE_minutes` et aucun gros parquet audio n'est téléchargé.
- API **1.17.0** et SQLite **v19** inchangés.

# 1.26.0 / API 1.17.0

- CCR-030 : nouveau **mode batch offline** pour retranscrire les sessions fermées à partir de leur audio retenu, sans modifier la transcription live ni la table `segments`.
- Configuration STT batch indépendante (`[batch.stt]`), avec `local_whisper`/faster-whisper `small` + `int8` par défaut lorsque le mode est activé.
- Fenêtres horaires configurables, y compris traversant minuit (`windows = ["22:00-04:00"]`) et timezone locale ou IANA ; une liste vide autorise 24/7.
- Worker batch basse priorité : pause hors fenêtre, en présence d'une session live ou de jobs de traitement prioritaires ; cession coopérative entre tranches audio.
- Les sessions fermées éligibles sont auto-enfilées et leur audio est protégé par un lease de rétention jusqu'au traitement.
- Chaque passage possède ses propres `batch_transcription_segments`, sa provenance/configuration/hash audio et son historique ; même source+config est idempotent, `force` crée une nouvelle version.
- Diarisation batch utilisée pour les frontières de tours, puis clustering acoustique segmentaire et matching des profils connus, sans apprentissage destructif ni propagation vers les segments live.
- Le rendu complet est publié comme `session_documents.mode = batch_transcript`, avec nom `.md` et téléchargement `text/markdown` via API.
- Nouveaux endpoints batch et téléchargement de document ; commandes CLI `batch-status` et `batch-enqueue`.
- SQLite **v19**, API **1.17.0** ; 175 tests de non-régression passent.

# 1.25.0 / API 1.16.0

- Reconnaissance speaker intra-session **segment par segment** : `speaker_cluster` est désormais piloté par les embeddings acoustiques, pas par l'identité supposée du label STT.
- Un même `chunk_N:SPEAKER_00` peut être scindé en plusieurs clusters Sx si les segments sont acoustiquement incompatibles ; inversement des labels STT différents peuvent converger vers le même Sx sur match fort.
- Suppression de la propagation `same-local-speaker` à confiance 1.0 : l'identité globale est réévaluée acoustiquement pour chaque segment ; un profil confirmé ne se propage qu'après match acoustique du cluster.
- La diarisation externe peut maintenant raffiner les **frontières de tours** même quand le STT fournit déjà un speaker natif. Le label STT est conservé comme prior/provenance, pas comme autorité d'identité.
- Les corrections humaines de profil ciblent le `speaker_cluster` réel et n'englobent plus tous les segments partageant un même label brut provider.
- Nouveaux réglages `[speaker]` : `intra_session_recognition`, `intra_session_match_confidence`, `intra_session_split_confidence`, `intra_session_match_margin`.
- API 1.16.0 et SQLite v18 inchangés ; 209 tests passent.

# 1.24.2 / API 1.16.0

- Fix `reference-benchmark` step 3 timeout: human reference now comes from the small text-only `linagora/SUMM-RE_minutes` dataset via Dataset Viewer `/filter`.
- No longer depends on the unavailable viewer for `ggfox00000/stt-summre-fr-test` (12.7 GB audio parquet mirror / TooBigContentError).
- Reference clipping is segment-aligned; boundary segments are selected by midpoint.
- API and SQLite schema unchanged.

# 1.24.1 / API 1.16.0

- Nouveau benchmark de référence intégré `ambient-transcriber reference-benchmark`.
- Sélection automatique d’un extrait SUMM-RE français de 30 s avec 4 locuteurs, référence textuelle alignée et RTTM.
- Exécute tous les modèles STT configurés avec WER/CER/RTF, puis le backend de diarisation configuré.
- Produit un rapport JSON unique, les artefacts de référence et un résumé console avec progression.
- Sélection `balanced` par défaut pour limiter le chevauchement; mode `diarization` pour un stress test.
- Aucun changement API ni SQLite.

# 1.24.0 / API 1.16.0

- CCR-029: statistiques persistantes du routage STT hybride local/provider.
- Nouveau `GET /api/v1/stt/routing/stats` et CLI `stt-routing-stats`, avec filtre session et décisions récentes.
- Agrégats en chunks, secondes audio, mots, caractères, latence/RTF, causes de débordement et transitions local↔provider.
- Les nouveaux événements `asr_chunk_transcribed` ajoutent `output_word_count`, `output_char_count` et `inserted_segment_count`; aucun transcript complet n'est dupliqué.
- Les stats audio sont rétrocompatibles avec les événements CCR-026; `text_metrics.coverage_percent` rend explicite la couverture des métriques texte historiques.
- SQLite reste v18; API contract 1.16.0.

# 1.23.0 / API 1.15.0

- CCR-028: garde anti-hallucination Whisper post-STT/pré-diarisation.
- Suppression conservatrice des crédits de sous-titrage connus seulement avec signal faible; ponctuation seule supprimée directement.
- faster-whisper expose désormais `avg_logprob`, `no_speech_prob` et `compression_ratio` par segment pour la décision.
- Événements persistants `stt_segment_discarded`, compteurs runtime et endpoint read-only `GET /api/v1/stt/hallucination-guard`.
- Un chunk entièrement filtré évite sherpa/voiceprints tout en terminant proprement le job STT.
- SQLite reste v18; API contract 1.15.0.

# 1.22.0 / API 1.14.0

- CCR-024: stockage hot/cold : DB/event log/staging sur SSD, archives audio retenues sur volume froid, déplacement à la fermeture avec fallback sans perte.
- CCR-025: préférences persistantes de sources `input:/output:`, API/CLI pour cibler microphones et sorties, `source_keys` pour les retraitements; les nouvelles configs ne capturent plus tous les micros physiques par défaut.
- CCR-026: routage STT hybride local -> provider sur backlog, seuils durée/âge, hystérésis de retour, quota/provider block respecté et provenance par segment.
- CCR-027: installation côte à côte Whisper `small`/`large-v3-turbo`, warmup + 1..5 runs, médiane RTF et ranking vitesse/qualité avec référence.
- Scripts automatisés pour migration SSD/USB, ajout de Whisper small et activation du routage hybride.
- SQLite v18; API contract 1.14.0.

# 1.21.0 / API 1.13.0

- CCR-022: continuation coordonnée d’une session `live_capture` fermée avec même `session_id`, timeline historique préservée et nouvelle archive de capture.
- CCR-023: annulation coopérative des retraitements audio (`cancelling`/`cancelled`), idempotence et préservation transactionnelle des effets.
- Lease temporaire de rétention pendant la transition de continuation; protection observable via `SessionAudioStatus`.
- SQLite v17; API contract 1.13.0.
- La demande entrante d’annulation numérotée CCR-021 est publiée sous CCR-023 car CCR-021 est déjà publié en API 1.12.0.

# 1.20.0 / API 1.12.0

- CCR-019: désidentification atomique d'un profil global de tous les clusters actifs d'une session, contraintes négatives conservées, embeddings concernés exclus du matching positif, invalidations transcript/speakers.
- CCR-020: extraction locale `.eml` / `message/rfc822` avec headers utiles, préférence text/plain, fallback HTML nettoyé et aucune injection implicite des PJ binaires.
- CCR-021: benchmark/comparaison de tous les modèles STT configurés sur le même audio, jobs persistants non destructifs, accord pairwise, WER/CER optionnels avec référence, latence/RTF.
- Nouveau `speech.provider_model` et registre optionnel `[speech.models.*]` pour conserver plusieurs cibles même quand le backend actif est local.
- CLI `stt-comparison-targets` et `stt-compare`.
- SQLite v16; API contract 1.12.0.

# 1.19.1 / API 1.11.0

- Correctif du probe `moss-transcribe.cpp`: le CLI upstream n'accepte pas `--help` comme commande racine.
- Le probe de readiness lance désormais le binaire sans argument et reconnaît sa sortie d'usage, ce qui valide le loader ELF sans charger le GGUF ni lancer d'inférence.
- Les erreurs réelles du loader (`error while loading shared libraries`, `cannot open shared object file`, `symbol lookup error`) restent détectées.
- Aucun changement de schéma SQLite ni de contrat API.

# 1.19.0 / API 1.11.0

- Release de réactivité/concurrence, sans changement de contrat HTTP ni de schéma SQLite (v15).
- Sépare `ensure_database_ready()` des diagnostics `initialize_database()` : plus de DDL/`PRAGMA integrity_check` sur les GET UI/API ordinaires.
- Connexions SQLite `query_only` pour les lectures chaudes et `/status` servi en priorité depuis le snapshot daemon.
- Liste des sessions optimisée : pagination avant agrégation des segments.
- Service daemon `Nice=5` pour préserver la priorité du processus API sous charge CPU locale.
- `local_moss.max_concurrency=1` par défaut, indépendamment de `daemon.processing_workers`.
- Readiness MOSS C++ avec probe réel du binaire; le faux probe racine `--help` a été corrigé en 1.19.1.
- 150 tests de non-régression et concurrence.

# 1.18.0 / API 1.11.0

- Résout CCR-013, CCR-014, CCR-015 et CCR-018.
- SQLite v15, migration additive.
- Provider quotas, speaker assignments, retained-audio reprocessing, targeted speaker reassignment + undo.

# 1.17.0

- API 1.10.0 / SQLite v14 inchangé.
- Nouveau backend de diarisation externe `sherpa_onnx` via le binaire `sherpa-onnx-offline-speaker-diarization` et deux modèles ONNX locaux.
- Fusion diarisation/STT : découpe aux timestamps mot avec Whisper, fallback par recouvrement dominant sans timestamps mot, labels STT natifs toujours prioritaires.
- `local_moss` privilégie désormais `moss-transcribe.cpp` + GGUF : binaire autonome, sortie JSON speaker-aware, threads/device configurables.
- Compatibilité MOSS 1.16 conservée : `runtime=auto` sans `model_path` utilise le serveur OpenAI-compatible loopback historique.
- Nouvelles commandes `diarization-backends`, `diarization-status`, `diarize`.
- Nouveaux endpoints `GET /api/v1/diarization/backends` et `GET /api/v1/diarization/status`; health enrichi.
- CCR-017 + `docs/LOCAL_DIARIZATION.md`; CCR-013/014/015 réintégrés dans le bundle de contrat.

# 1.16.0

- API 1.9.0 / SQLite v14 inchangé.
- Nouvelle abstraction STT `provider | local_whisper | local_moss`, rétrocompatible : `provider` reste le défaut.
- `local_whisper` : `faster-whisper` chargé à la demande, `large-v3-turbo` par défaut, VAD Ambient conservé, timestamps mot, concurrence bornée par `num_workers`.
- `ambient-transcriber stt-whisper-install` installe explicitement le runtime dans le venv persistant ; aucun téléchargement de modèle implicite (`allow_download=false`).
- `local_moss` : MOSS-Transcribe-Diarize via serveur OpenAI-compatible loopback, probe `/health`, `verbose_json` normalisé vers `segment.speaker`.
- Garde-fou privacy : `local_moss` refuse toute URL non-loopback.
- `GET /api/v1/stt/backends`; statut/health enrichis avec backend et capacités.
- Imports audio, vérification et workers utilisent désormais le backend STT sélectionné.
- Provenance `segments.stt_engine` enrichie pour les moteurs locaux.
- CCR-016 + documentation `docs/LOCAL_STT.md`.

# 1.15.0

- API 1.8.0 / SQLite v14.
- Rétention audio persistante par stream de session, distincte du spool STT, avec modes `none|rolling|flagged-only|all`.
- Politique rolling configurable : nombre de sessions, âge, quota disque strict et protection explicite `keep_audio`.
- Lecture audio de session via lease/gate anti-réingestion et HTTP Range.
- Nouvelle racine persistante `storage.data_root` et chemin audio indépendant `storage.retained_audio_path`.
- `storage-status` et migration `storage-migrate` : arrêt coordonné des services, backup SQLite WAL-safe, copie+hash, réécriture des chemins absolus, config atomique, redémarrage.
- Compatibilité config 1.14.x : si `data_root` est absent, le parent de `database_path` devient automatiquement la racine logique.
- `reset-data` et suppression métier de session nettoient aussi l’audio retenu.

# 1.14.1

- Packaging Python : ajout d'un venv applicatif persistant dans `~/.local/share/ambient-transcriber/venv`, partagé entre les releases.
- CLI, daemon et API utilisent le même interpréteur du venv ; le bootstrap 1.14.0 -> 1.14.1 réécrit automatiquement le launcher historique.
- Nouvelle commande `ambient-transcriber speaker-neural-install` pour installer explicitement `speakeronnx` dans ce venv, sans modifier le Python système.
- Nouvelle commande `ambient-transcriber python-env-status`; `speaker-recognition-status` expose aussi l'environnement Python courant.
- Aucun téléchargement implicite de modèle neural ; le modèle reste téléchargé uniquement lors d'un `speaker-neural-reindex --allow-download` explicite.
- API inchangée (1.7.0), SQLite inchangée (v13).

# 1.14.0

- API 1.7.0 / SQLite v13.
- Reconnaissance speaker multi-modèles : moteur portable conservé + moteur neural CPU optionnel `speakeronnx`/WeSpeaker.
- Modes `portable|hybrid|neural`; aucune dépendance ML imposée à l'installation de base et aucun téléchargement implicite de modèle par l'API/service.
- Matching cross-device multi-modèles avec normalisation des cosines par moteur, accord inter-modèles et décisions humaines toujours prioritaires.
- `speaker-benchmark` : calibration locale reproductible (same/different pairs, cross-device, FAR/FRR, seuil/marge recommandés).
- `speaker-neural-reindex` : enrichissement des profils existants à partir des samples audio persistants, sans attendre de nouvelles captures.
- Suggestions de doublons enrichies multi-modèles, multi-device, multi-session et signal LLM secondaire; aucune fusion automatique.
- `speaker-recognition-status` et API associée pour l'UI/backoffice.

# 1.13.0

- API 1.6.0 / SQLite v12.
- Split manuel intra-segment multi-speaker avec parent audité, enfants visibles, timing approximatif explicite et undo.
- Rematching itératif des speakers `unresolved` après corrections humaines, suggestions persistées, accept/reject et contraintes négatives.
- Nettoyage contrôlé des profils speakers legacy parasites avec dry-run et conversion des embeddings récupérables en observations session-local.
- Correctif refinement: `finish_reason=length|max_tokens` est traité avant `message.content`, donc `content=null` déclenche le split adaptatif.

# 1.12.1

- Correctif self-update: les tests provider n'utilisent plus la base SQLite réelle de l'utilisateur.
- Le test du circuit breaker utilise désormais une base temporaire hermétique.
- L'updater 1.12.1+ exécute les tests de release avec des racines XDG temporaires (config/data/runtime), empêchant toute fuite d'état utilisateur vers les tests.
- Aucun changement de schéma SQLite ni de contrat API (reste API 1.5.0).

# Changelog

## 1.12.0 — 2026-08-27

- API 1.5.0: création/suppression explicite de sessions (CCR-007).
- Session boundary coordonnée API ↔ daemon avec ACK et `replace_active`.
- Suppression métier: transcript, jobs/spool, samples, PJ/documents/suggestions; profils globaux confirmés préservés.
- Speakers non résolus session-local: plus de création automatique de profils `unknown`.
- Observations acoustiques promues uniquement après confirmation humaine.
- Suggestions de doublons de profils sans merge automatique.
- Routage provider `system|direct|proxy|auto`, fallback direct uniquement sur panne réseau proxy et cache de route.
- SQLite v11.

## 1.11.0 — 2026-08-27

- Matching speakers cross-device: score plafonné par `source_node`, marges configurables et exclusion des profils fusionnés.
- Anti-drift: un embedding issu d'un auto-match n'entraîne plus automatiquement le profil; une confirmation humaine réactive les références concernées.
- Assistance LLM à l'identification: suggestions persistées avec raisons/preuves et combinaison optionnelle avec le score acoustique; aucune attribution automatique.
- Pièces jointes par session, stockage local, hash/déduplication, extraction locale TXT/MD/JSON/CSV/HTML/DOCX et PDF via `pdftotext` si disponible.
- Génération Markdown persistée/idempotente: modes `conversation` et `summary`, prompts par défaut personnalisables, historique et provenance des PJ utilisées.
- API 1.4.0, SQLite v10.
- `reset-data` supprime aussi les pièces jointes persistées.

## 1.10.0 — 2026-08-26

- Quota provider journalier dur : détection `quota_exhausted`, bloc persistant jusqu’au prochain reset estimé ou levée manuelle, plus de probes/appels métier inutiles pendant le bloc.
- Mode natif `record-only` : `stt-pause`, `stt-resume`, `stt-status`; capture/VAD/spool continuent sans aucun appel STT et le backlog est protégé de l’expiration.
- Gestion speakers avancée : merge non destructif, split par cluster de session, audit et undo idempotent avec détection de conflit. API 1.3.0 / CCR-003.
- Métriques globales : `metrics` et `endurance-report --hours N` pour backlog, spool, provider blocks, événements et sessions fantômes.
- Sessions fantômes : purge automatique uniquement des sessions live fermées sans segment, sans sample et sans job pending/running; les sessions record-only/backlog sont conservées.
- SQLite schema v9 (`runtime_settings`, `provider_blocks`, `speaker_operations`, `speaker_profiles.merged_into_profile_id`).

## 1.9.1 — 2026-08-25

Patch de sûreté du spool/jobs découvert par le test d'upgrade 1.8.0 → 1.9.0.

- Corrige les comparaisons temporelles de `processing_jobs`: les timestamps ISO avec offsets `+HHMM`, `+HH:MM` ou UTC ne sont plus comparés comme de simples chaînes.
- Un job `pending` dont l'expiration est réellement future protège maintenant toujours son WAV contre le GC du spool, indépendamment du fuseau/format d'offset.
- `claim_job` applique la même comparaison temporelle robuste à `expires_at` et `next_attempt_at`.
- Les leases de preview CCR-002 utilisent également les comparaisons datetime normalisées pour expiration/release/conflit.
- Ajoute des tests de régression avec timestamps UTC et offset local.
- Aucun changement API : contrat public reste `1.2.0`, SQLite reste schéma v8.

## 1.9.0 — 2026-08-21

- P0 refinement : batching dimensionné par budget de sortie, split pondéré par texte jusqu’au segment unitaire, plus d’échec sur profondeur max ; budget provider épuisé => résultat partiel idempotent/reprenable.
- P0 observabilité : logs JSON structurés par appel de refinement et par job STT/provider (taille, latence, finish_reason, retry, erreurs/quota).
- P0 capture : watchdog de progression PCM ; restart ciblé des streams figés et détection de changement `object.serial`.
- P0 spool/jobs : le GC ne supprime plus un WAV possédé par un job pending/running ; audio manquant devient terminal immédiatement avec `audio_gap`.
- P1 : commande destructive confirmée `ambient-transcriber reset-data`.
- P1 / CCR-002 : samples audio courts persistants, preview lease isolée, gate globale d’ingestion avec ACK daemon, Range HTTP et timeout. API 1.2.0, SQLite v8.
- Nettoyage config : suppression de la clé sans effet `[refinement].enabled`.

## 1.8.0 — CCR-001 / désidentification speaker

- API contract 1.1.0 : `DELETE /api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}` ;
- suppression idempotente de l'association Sx -> profil global sans suppression du profil ;
- contraintes négatives persistantes et blocage acoustique de reproposition immédiate ;
- embeddings rejetés conservés mais exclus du matching positif ;
- confirmation manuelle ultérieure autoritaire et réversible ;
- SQLite schema v7 (`speaker_match_rejections`, `speaker_embeddings.matching_eligible`) ;
- CCR-001 publiée dans la Contract Release 1.1.0.

## 1.7.1 — refinement adaptatif sur réponses tronquées

- corrige l'échec `finish_reason=length` lorsqu'un demi-batch restait encore trop gros ;
- split désormais récursif : `max_retry_calls` est interprété comme profondeur maximale de split (la valeur historique `2` permet donc deux niveaux), et `max_provider_calls_per_run` reste le garde-fou global ;
- distingue explicitement les réponses tronquées et expose `truncated_batches`, `adaptive_splits` et `max_split_depth` dans le résultat de `refine-session` ;
- relève `refinement.max_completion_tokens` par défaut de 2500 à 4000 pour réduire les troncatures sans multiplier les appels ;
- aucune migration SQLite ni évolution du contrat API.

## 1.7.0 — buffering ASR qualité / métriques

- découple la segmentation VAD de la granularité envoyée au STT : une fin de parole ne déclenche plus systématiquement un appel Whisper ;
- nouveau buffer ASR par stream, activé par défaut : minimum cible 8 s, cible 18 s, plafond 30 s ;
- les petits buffers (< 8 s) attendent jusqu'à 4 s d'inactivité pour tenter d'agréger la phrase suivante ; les buffers >= 8 s sont flushés après 1,5 s d'inactivité ;
- conservation de la timeline réelle entre régions rapprochées, avec synthèse du silence manquant si nécessaire ;
- suppression des overlaps VAD internes avant agrégation afin de ne pas dupliquer l'audio dans un même appel ;
- overlap de contexte inter-**chunks ASR** de 2,5 s par défaut, uniquement si la reprise arrive dans les 5 s et sans jamais dépasser la fenêtre maximale ;
- conservation du mode legacy avec `asr_buffer_enabled = false` ;
- métriques persistées par chunk (`fresh/input duration`, nombre de régions VAD, overlap, attente buffer, latence provider, realtime factor) via `session_events` ;
- nouvelle commande `ambient-transcriber asr-stats [--session ID]` ;
- état runtime enrichi avec `vad_regions`, `asr_chunks`, buffers en cours et métriques ASR agrégées ;
- aucun changement du contrat métier `/api/v1` : API contract reste `1.0.1` ;
- 73 tests automatisés au moment de la validation complète.

## 1.6.0 — hébergement UI production / contract workflow

- port API local par défaut `127.0.0.1:8766` ; la configuration utilisateur existante continue de primer ;
- service du build UI statique sur la même origine que `/api/v1` ;
- fallback SPA pour navigations HTML, sans capturer `/api/*`, `/docs` ni OpenAPI ;
- compatibilité maintenue des anciennes routes API non versionnées pour les clients non-HTML ;
- commande `ui-install` : ZIP sûr, SHA-256 optionnel, manifest, contrôle de compatibilité API et bascule atomique `ui/current` ;
- commande `ui-status` ;
- cache différencié `index.html` / assets fingerprintés et headers de sécurité statiques ;
- contrat API patch `1.0.1` (aucun changement de forme métier), serveur OpenAPI par défaut mis à jour vers `8766` ;
- workflow officiel `OpenAPI + CCR + Contract Release` intégré au dépôt ;
- commande `contract-release` pour générer le bundle de contrat courant.

## 1.5.0 — API métier v1 / frontend handoff

- API publique versionnée sous `/api/v1`, distincte des routes historiques de supervision.
- Contrat OpenAPI 3.1 détaillé (`contracts/openapi.yaml` et `.json`) avec exemples et types TypeScript de handoff.
- Swagger UI sur `/docs` et contrat runtime sur `/api/v1/openapi.json`.
- CORS localhost configurable pour un frontend indépendant (Vite/React/SvelteKit/etc.).
- Pagination et filtres de sessions.
- Transcript en vue `segments` ou `utterances` consolidées à la volée.
- API speakers globale, samples textuels et association manuelle cluster de session -> profil global.
- Recherche FTS5 et contrôles pause/resume.
- SSE `/api/v1/events` pour invalider sessions/transcript/speakers côté frontend.
- Erreurs standardisées avec `code`, `message`, `request_id`.
- Anciennes routes maintenues pour compatibilité, mais exclues du contrat public v1.

## 1.4.1

- Corrige le crash à l’arrêt du daemon : `CaptureManager._stop(key)` masquait la méthode interne `threading.Thread._stop()`, appelée par `Thread.join()`.
- Renomme la méthode de gestion en `_stop_capture(key)`.
- Ajoute un test de régression qui démarre et joint réellement `CaptureManager`.

## 1.4.0

- `refine-session` devient idempotent : hash par segment (`texte + speaker + modèle + version de prompt`) et 0 appel provider si rien n'a changé ;
- option `refine-session --force` pour retraitement intégral explicite ;
- batching texte quota-aware : 48 segments / 9000 caractères par défaut, avec compteur `provider_calls`, `batches`, `retries` ;
- cache persistant de la capacité `json_schema` / `json_object` du provider pour ne pas répéter les appels de fallback ;
- budget de retries borné et split contrôlé en cas de JSON invalide/tronqué ;
- schéma SQLite v6 : métadonnées de raffinement + rattachement de profils vocaux globaux ;
- voiceprint CPU local `portable-spectral-pitch-v1`, calculé avant suppression du WAV temporaire ;
- catalogue global `speaker_profiles` / `speaker_embeddings`, plusieurs références par profil et matching inter-sessions conservateur ;
- commandes `speakers`, `speaker-show`, `speaker-name` ;
- affichage `speaker_display` priorise le nom du profil global, sinon `Unknown-<id>` ;
- 45 tests automatisés au moment du packaging.

## 1.3.0

- réconciliation de speaker **à l'échelle de la session** avec labels stables `S1`, `S2`, ... ;
- conservation simultanée du label brut provider (`chunk_N:SPEAKER_XX`) et du cluster de session pour la traçabilité ;
- ancre acoustique configurable après une coupure VAD naturelle : ~2 s de voix précédente sont réinjectées si la conversation reprend dans les 5 s ;
- l'ancre dupliquée est dédupliquée puis utilisée comme preuve pour raccorder le speaker du nouveau chunk ;
- contrainte dure : deux speakers différents observés dans un même appel `diarized_json` ne sont jamais fusionnés par transitivité ;
- les noms confirmés via `speaker-set` empêchent une fusion contradictoire ;
- nouvelles commandes `speaker-map` et `speaker-reconcile` ;
- schéma SQLite v5 : clusters/membres de speakers + champs matérialisés sur les segments ;
- correction du parseur `pw-dump` : accepte plusieurs documents JSON concaténés et du bruit avant JSON, ce qui élimine l'erreur `Extra data` observée sur PipeWire natif ;
- 41 tests automatisés au moment du packaging.


## 1.2.0

- capture automatique de tous les microphones physiques disponibles, y compris non-default/SUSPENDED ;
- overlap STT configurable (2 s par défaut) uniquement sur coupure forcée à 30 s ;
- prévention d'un chunk constitué uniquement de l'overlap ;
- déduplication same-stream des répétitions générées par overlap ;
- déduplication des vues PipeWire-Pulse / PipeWire natives via identité logique de stream ;
- raffinement par JSON Schema strict, fallback json_object/prompt et split automatique des lots invalides/tronqués ;
- validation complète des IDs avant écriture de `refined_text` ;
- sélection `auto` du modèle de raffinement privilégiant un modèle non orienté code ;
- tests provider 401, 429/Retry-After, 503 ;
- 33 tests automatisés au moment du packaging.

## 1.1.0

- découverte des streams clients ouverts via `source-outputs` / `sink-inputs` ;
- capture simultanée des defaults et endpoints non-default réellement utilisés ;
- registry SQLite v4 : devices, endpoints, streams, associations de session, événements ;
- corrélation input/output d'un même device et continuité de session multi-device ;
- recouvrement de switch par grace period ;
- exclusion des propres captures Ambient ;
- déduplication entre nodes distincts ;
- événements `audio_gap` pour quota/rétention ;
- commande `ambient-transcriber streams`.

## 1.0.1

- provider générique ;
- circuit breaker et file persistante ;
- noms de services stables ;
- daemon continu, VAD et import unifié.
