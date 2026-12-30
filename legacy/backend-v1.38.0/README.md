# Ambient Transcriber 1.35.2

La 1.35.2 corrige la reconstruction des mots Vosk après diarisation afin de conserver les espaces. La 1.35.1 corrige une régression critique de 1.35.0 empêchant `CaptureManager` d’instancier les captures, ainsi que la résolution du modèle Vosk lorsque Whisper reste actif. La 1.35 conserve exactement l’état **Record / Live** après restart et ajoute **Vosk** comme backend STT local sélectionnable/comparable. La 1.34 ajoute la **progression batch persistée** (pourcentage, audio traité/restant, ETA) et poursuit le découpage interne du daemon, des primitives média/speaker et du CLI. La 1.32 ajoute le **cache HTTP piloté par le backend** (`Cache-Control`, `ETag`, `304`) pour réduire les transferts et le parsing UI des représentations inchangées. La 1.31 ajoute la **pagination scalable du transcript** et des collections historiques. La 1.30 ajoute le **pilotage batch explicite** (Run now, annulation, anti-retraitement automatique, merge compatible avec batch pending), dissocie **Record** de la **transcription live** persistante et ajoute un benchmark reproductible des performances API.

La 1.27 complète le mode batch offline : observabilité UI/API, suppression des jobs pending, titrage des sessions sans titre, comparaison/promotion explicite vers une nouvelle révision live, benchmark multi-échantillons et commandes de cycle de vie cohérentes daemon+API.


La 1.25 refond l'attribution des locuteurs : la diarisation sert surtout à découper les tours de parole, tandis que les **embeddings acoustiques segmentaires** décident de S1/S2 et de l'identité globale. Un label STT `SPEAKER_00` n'est plus une preuve d'identité et peut être scindé automatiquement.

La 1.24 ajoute les **statistiques du routage STT hybride** : l'UI/CLI peut mesurer la part réellement déportée vers le provider en secondes audio, chunks et volume de texte, avec causes et transitions.

La 1.23 ajoute un **garde anti-hallucination Whisper** conservateur : crédits de sous-titrage connus + signaux faibles sont écartés avant diarisation/persistance, avec audit API.

Ambient Transcriber est un daemon utilisateur Linux qui observe PipeWire/PipeWire-Pulse, capture les flux audio pertinents, segmente localement la parole, regroupe les régions VAD en fenêtres ASR plus riches, les transmet au backend STT sélectionné (provider distant, Whisper local, MOSS local ou Vosk local) et stocke la transcription dans SQLite/FTS5.

Le cœur reste **agnostique des appareils, applications et fournisseurs**.

## Cache HTTP API (1.32)

API 1.23 publie des politiques `Cache-Control` par famille d’endpoint et des `ETag` sur les GET revalidables. Les collections métier utilisent `private, no-cache` + `304`, tandis que `/storage` et les catalogues ont des TTL courts. Voir `docs/HTTP_CACHING-v1.23.0.md`.

1.33 sécurise la reprise des batchs interrompus : un job `running` est récupéré sur la **même ligne logique** au redémarrage, sans nouvel auto-enqueue. SQLite passe à v22 pour tracer `logical_key` et les métadonnées de reprise.

1.34 persiste désormais un checkpoint pour chaque chunk batch terminé. L'UI peut afficher `progress`, les secondes traitées/restantes et `eta_seconds`; un restart conserve ces checkpoints et ne retranscrit pas les chunks déjà validés. SQLite passe à v23.

1.36 ajoute un export Markdown brut et déterministe du transcript, téléchargeable sans LLM, et rend le provider des documents LLM réellement héritable de `refinement.provider`. Voir `docs/FRONTEND_HANDOFF-v1.27.0.md`.

1.35 persiste durablement `recording_enabled` dans SQLite et restaure l’état avant l’ouverture des captures. Elle ajoute aussi `local_vosk`, dépendance optionnelle, au registre STT, au batch, aux comparaisons et au benchmark de référence. Voir `docs/VOSK_STT-v1.26.0.md` et `docs/CAPTURE_STATE_PERSISTENCE-v1.26.0.md`.

## Pagination des sessions longues (1.31)

API 1.22 ajoute `limit + cursor` au transcript. Les nouveaux clients peuvent rendre la première page sans charger toute une session, puis poursuivre avec `page.next_cursor`. Les historiques croissants gagnent une pagination réelle `limit + offset + page`. Voir `docs/PAGINATION-v1.22.0.md`.


## Benchmark de référence STT + diarisation

Pour comparer tous les modèles STT configurés sur le même extrait français de 30 s avec 4 locuteurs, référence humaine et RTTM :

```bash
ambient-transcriber reference-benchmark --work-dir ./ambient-reference-benchmark
```

Voir `docs/REFERENCE_BENCHMARK.md`.


## Nouveautés 1.22

- **stockage hot/cold** : DB, event log, staging et modèles sur SSD; gros WAV retenus sur volume USB/archive, avec déplacement à la fermeture et fallback sans perte ;
- **sélection persistante des sources** : UI/CLI peut désactiver un micro redondant; `capture_all_physical_microphones=false` devient le défaut des nouvelles configs ;
- **routage STT hybride** : local nominal, provider pour les nouveaux jobs quand le backlog dépasse les seuils, avec hystérésis et provenance du moteur réellement utilisé ;
- **Whisper multi-profils** : installation de `small` à côté de `large-v3-turbo`, warmup + répétitions et ranking RTF/WER dans `stt-compare`.

Automatisation : `scripts/configure_hot_cold_storage.sh`, `scripts/setup_whisper_small.sh`, `scripts/enable_hybrid_stt.sh`. Voir `docs/PERFORMANCE_ROUTING_AND_STORAGE.md`.

## Nouveautés 1.21

- continuation d’une session live fermée conservant son `session_id` et son historique (`POST .../continue`) ;
- annulation coopérative des jobs de retraitement audio (`POST .../cancel`) ;
- protection temporaire des archives rolling pendant la transition.

## Nouveautés 1.20

- comparaison non destructive de tous les modèles STT configurés (`stt-compare`, jobs API, RTF/WER/CER) ;
- désidentification atomique d'un profil speaker sur une session (CCR-019) ;
- fichiers `.eml` utilisables comme contexte documentaire local (CCR-020).

Voir `docs/STT_COMPARISON.md` et `docs/EML_CONTEXT.md`.

Contract Release courante : **API 1.24.0**, SQLite **v22**. Voir `contracts/releases/1.24.0/release-notes.md`.

### Batch / Record-Live / performances — 1.30

- Run now : `POST /api/v1/batch/run-now`, CLI `batch-run-now`.
- Annulation : `POST /api/v1/batch-transcriptions/{id}/cancel`, CLI `batch-cancel`.
- Auto-enqueue : une session déjà batchée `completed` n’est plus retraitée automatiquement par défaut.
- Merge : un batch source `pending` est annulé puis un nouveau batch est enfilé sur la session fusionnée ; `running|cancelling` reste bloquant.
- Capture : `GET|PATCH /api/v1/capture/state` sépare Record et préférence de transcription live.
- Perf API : `ambient-transcriber api-benchmark` produit min/p50/p95/p99/max.
- Handoff UI : `docs/FRONTEND_HANDOFF-v1.24.0.md`.

### Sessions structurelles / speaker reset — 1.29

- Split/merge : `POST /api/v1/sessions/{id}/split`, `POST /api/v1/sessions/merge`, avec `dry_run=true` par défaut.
- Audit : `GET /api/v1/session-structure-operations`.
- Reset speaker : `POST /api/v1/speaker-recognition/reset` (`acoustic` ou `full`).
- Guides UI : `docs/SESSION_STRUCTURAL_EDITING-v1.20.0.md`, `docs/SPEAKER_LEARNING_RESET-v1.20.0.md`.



## Réactivité UI / concurrence — 1.19

La 1.19 conserve **API 1.11.0** et SQLite **v15** mais retire les opérations de migration/intégrité des chemins GET ordinaires. Les lectures UI importantes sont `query_only`, `/status` réutilise le snapshot du daemon, et la liste des sessions ne parcourt plus tous les segments avant pagination.

Pour les backends locaux lourds, le daemon est lancé avec une priorité CPU légèrement inférieure à l'API. `local_moss` sérialise en plus ses inférences C++ par défaut (`max_concurrency=1`) et son statut `ready` vérifie réellement l'exécution du binaire.

Voir `docs/PERFORMANCE_AND_CONCURRENCY.md`.



## Workflow UI / recovery — 1.18

La 1.18 résout les CCR-013/014/015/018 et passe SQLite en schéma v15 (migration automatique additive) :

- `GET /api/v1/provider-quotas` : quotas provider normalisés, avec `unknown`/`null` lorsque la métrique n’existe pas ;
- `GET /api/v1/speakers/{profile_id}/assignments` : vue exhaustive « Utilisé dans » ;
- `POST /api/v1/sessions/{session_id}/audio/reprocess` : dry-run puis job de retraitement depuis l’audio retenu (`stt`, `diarization`, `full`; `append`, `replace`, `revision`) ;
- `POST /api/v1/sessions/{session_id}/speaker-segment-reassignments` : corriger uniquement les passages sélectionnés, avec cluster manuel, audit et undo.

Contract Release : **API 1.11.0**. Voir `docs/FRONTEND_HANDOFF.md` et `contracts/releases/1.11.0/release-notes.md`.


## STT + diarisation locale — 1.17

La 1.17 conserve l'abstraction `STTBackend` de 1.16 et ajoute une couche de diarisation indépendante, avec les runtimes locaux légers de 1.17 :

- `provider` : comportement historique, par défaut ;
- `local_whisper` : `faster-whisper` / `large-v3-turbo`, timestamps mot ;
- `local_moss` : **`moss-transcribe.cpp` + GGUF recommandé**, avec transcription, timestamps et speakers natifs ; le serveur OpenAI-compatible loopback de 1.16 reste compatible ;
- `speaker.diarization.backend = "sherpa_onnx"` : diarisation locale via un binaire sherpa-onnx + modèles ONNX, utilisable avec Whisper, MOSS ou un provider ; depuis la 1.25 son rôle principal est la détection de frontières de tours.

État :

```bash
ambient-transcriber stt-backends
ambient-transcriber stt-status
ambient-transcriber diarization-backends
ambient-transcriber diarization-status
```

Depuis la 1.25, sherpa-onnx peut aussi raffiner les frontières d’un segment MOSS : le label speaker natif reste conservé comme provenance/prior, mais l’identité finale S1/S2 est décidée acoustiquement segment par segment. Avec Whisper, les timestamps mot permettent toujours la découpe précise aux changements. La diarisation est best-effort par défaut (`required=false`).

Voir `docs/LOCAL_STT.md` et `docs/LOCAL_DIARIZATION.md`.

API **1.10.0** : diarisation locale et runtime MOSS C++.


## Rétention audio et stockage — 1.15

La 1.15 peut conserver un WAV continu par source réellement rattachée à une session. Cet audio est distinct du spool STT et permet de garder la matière source après un quota/panne provider.

Configuration recommandée :

```toml
[audio.session_retention]
mode = "rolling"          # none | rolling | flagged-only | all
keep_sessions = 5
max_age_days = 3
max_disk_mb = 2048

[storage]
data_root = "~/.local/share/ambient-transcriber/data"
# optionnel : stockage audio sur un autre disque
# retained_audio_path = "/mnt/ssd/ambient-audio"
```

État et protection :

```bash
ambient-transcriber audio-retention-status
ambient-transcriber audio-retention-status --session 7
ambient-transcriber session-audio-retain 7
ambient-transcriber session-audio-release 7
```

Déplacer toutes les données persistantes :

```bash
ambient-transcriber storage-status
ambient-transcriber storage-migrate /mnt/data/ambient-transcriber --dry-run
ambient-transcriber storage-migrate /mnt/data/ambient-transcriber --yes
```

Par défaut, la source n’est pas supprimée après migration. Utiliser `--remove-source` seulement après validation. La migration arrête les services actifs, fait un backup SQLite compatible WAL, copie et vérifie les fichiers, réécrit les chemins persistés/config, puis redémarre les services qui étaient actifs.

La lecture de l’audio retenu depuis l’UI passe obligatoirement par un lease de preview : le daemon coupe l’ingestion pendant le playback pour éviter de retranscrire sa propre sortie.


## Nouveautés 1.13

- split manuel d'un segment contenant plusieurs locuteurs : `segment-split`, historique et undo ;
- rematching itératif des speakers non résolus après corrections humaines : `speaker-rematch-session`, accept/reject ;
- nettoyage sûr des anciens profils « Profil #N » : `speaker-prune-legacy --dry-run` puis `--yes` ;
- refinement robuste à `finish_reason=length` avec `message.content=null` ;
- API **1.6.0**, SQLite **v12**.

Exemples :

```bash
ambient-transcriber speaker-rematch-session 7 --dry-run
ambient-transcriber speaker-rematch-session 7
ambient-transcriber speaker-rematch-suggestions 7
ambient-transcriber speaker-prune-legacy --dry-run
```

Pour scinder un segment, fournir un JSON :

```json
{
  "parts": [
    {"text": "Oui, je l'envoie.", "speaker_profile_id": 3},
    {"text": "Parfait, merci.", "speaker_profile_id": 7}
  ]
}
```

```bash
ambient-transcriber segment-split 123 --parts-json split.json
```

## Nouveautés 1.11

- matching speaker plus conservateur entre périphériques et anti-drift des profils ;
- `speaker-suggest-identities SESSION` : aide LLM textuelle, sans attribution automatique ;
- pièces jointes de session locales (`attachment-add`, `attachments`) utilisables comme contexte LLM ;
- `render-session SESSION --mode conversation|summary` : génération Markdown persistée et idempotente ;
- API **1.4.0**, SQLite **v10**.

Exemples :

```bash
ambient-transcriber attachment-add 42 ~/Documents/ordre-du-jour.pdf --kind agenda
ambient-transcriber speaker-suggest-identities 42
ambient-transcriber render-session 42 --mode conversation --output ~/conversation-42.md
ambient-transcriber render-session 42 --mode summary --output ~/resume-42.md
```


## Nouveautés 1.9

- refinement adaptatif : batches dimensionnés selon le budget de sortie, split pondéré par texte sans limite de profondeur bloquante ;
- si `max_provider_calls_per_run` est atteint, les résultats déjà obtenus sont persistés et la commande retourne `complete=false` au lieu d'échouer ;
- logs JSON structurés pour refinement, jobs STT et erreurs provider ;
- watchdog capture : restart ciblé si un ffmpeg reste vivant sans progression PCM ou si `object.serial` change ;
- spool robuste : un WAV référencé par un job pending/running n'est jamais supprimé par le GC générique ;
- `ambient-transcriber reset-data` pour un reset métier complet et coordonné ;
- CCR-002 / API **1.2.0** : samples speaker audio courts + preview isolée sans réingestion ;
- SQLite passe en schéma v8 ;
- la clé historique `[refinement].enabled` est supprimée car elle n'avait aucun effet.

Les unités systemd restent stables :

```text
ambient-transcriber.service
ambient-transcriber-api.service
```

## Prérequis

Ubuntu 24.04 / Python >= 3.11 :

```bash
sudo apt install -y \
  python3 pipewire pipewire-bin pipewire-pulse wireplumber \
  pulseaudio-utils ffmpeg unzip
```

## Mise à jour depuis une version installée récente

```bash
ambient-transcriber self-update \
  ~/Téléchargements/ambient-transcriber-v1.33.0.zip \
  --sha256 '<empreinte-sha256>'
```

Puis :

```bash
ambient-transcriber --version
ambient-transcriber doctor
ambient-transcriber streams
ambient-transcriber status
```

La configuration et SQLite sont conservés. Les nouveaux paramètres absents d'une ancienne config prennent leurs valeurs par défaut dans le code.

## Reconnaissance des interlocuteurs — 1.14

Ambient conserve le moteur `portable-spectral-pitch-v1` sans dépendance lourde et peut ajouter un moteur neural CPU optionnel basé sur `speakeronnx`/WeSpeaker. Les embeddings restent versionnés par modèle et les décisions humaines (confirmation/rejet) restent autoritaires.

État courant :

```bash
ambient-transcriber speaker-recognition-status
```

Benchmark/calibration sur les profils déjà confirmés :

```bash
ambient-transcriber speaker-benchmark --model portable-spectral-pitch-v1
ambient-transcriber speaker-benchmark --model speakeronnx:wespeaker-resnet34
```

Ambient 1.14.1 utilise un environnement Python persistant, partagé entre les releases :

```text
~/.local/share/ambient-transcriber/venv/
```

Le CLI, le daemon et l'API utilisent ce même venv. Vérification :

```bash
ambient-transcriber python-env-status
```

Le neural reste optionnel. Installation explicite, sans `sudo pip` ni `--break-system-packages` :

```bash
ambient-transcriber speaker-neural-install
```

Cette commande installe `speakeronnx` uniquement dans le venv Ambient. Aucun modèle n'est téléchargé à ce stade. Puis téléchargement explicite du modèle lors d'un reindex volontaire :

```bash
ambient-transcriber speaker-neural-reindex --model wespeaker-resnet34 --dry-run
ambient-transcriber speaker-neural-reindex --model wespeaker-resnet34 --allow-download
```

Une fois le modèle présent localement, activer par exemple :

```toml
[speaker]
backend = "hybrid"
neural_model = "wespeaker-resnet34"
neural_allow_download = false
```

Le service n'effectue alors aucun téléchargement réseau : il utilise le modèle déjà présent, sinon il retombe sur le moteur portable en mode `hybrid`.


## Installation neuve

```bash
unzip ambient-transcriber-v1.33.0.zip
cd ambient-transcriber-v1.33.0
./scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"
```

L'installateur ne démarre pas le daemon automatiquement.

## Configuration provider

```toml
[providers.main]
type = "openai_compatible"
base_url = "https://votre-endpoint"
api_key_env = "TRANSCRIBER_API_KEY"
timeout_seconds = 180
failure_threshold = 2
cooldown_seconds = 15.0
max_cooldown_seconds = 300.0
health_path = "/v1/models"

[speech]
backend = "provider"
provider = "main"
model = "votre-modele-stt"
language = "fr"
response_format = "diarized_json"
```

Configurer la clé puis vérifier :

```bash
ambient-transcriber configure-key
ambient-transcriber provider-status
ambient-transcriber models
```

Pour basculer en local :

```toml
[speech]
backend = "local_whisper"  # ou local_moss
model = ""                 # utilise le modèle par défaut du backend
```

Voir `docs/LOCAL_STT.md` pour les paramètres CPU/CUDA, l'installation explicite de `faster-whisper` et le serveur MOSS.

## Politique de capture 1.3

```toml
[daemon]
capture_microphone = true
capture_system_monitor = true
capture_default_fallback = true
capture_all_physical_microphones = true
capture_active_streams = true
capture_native_pipewire_streams = true
max_concurrent_capture_streams = 8
```

Ambient capture par défaut :

1. **tous les microphones matériels disponibles** ;
2. le monitor de la sortie par défaut ;
3. les endpoints non-default réellement ouverts par des clients ;
4. les mêmes relations découvertes directement dans le graphe PipeWire natif.

Un micro `SUSPENDED` est considéré comme disponible : Ambient l'ouvre et PipeWire le réveille. Les propres processus de capture d'Ambient sont exclus de la découverte client.

Diagnostic :

```bash
ambient-transcriber audio-list
ambient-transcriber streams
```

Dans `streams`, un micro matériel non-default doit notamment porter la raison :

```text
physical-input
```

Les représentations Pulse/native du même stream client sont fusionnées lorsque `object.serial` permet de les identifier comme un même objet.

## Sessions

Une session représente une continuité conversationnelle, pas un device. Plusieurs micros et sorties peuvent lui être rattachés. Le rattachement utilise notamment :

- continuité temporelle ;
- device physique ;
- directions input/output complémentaires ;
- applications communes ;
- endpoints par défaut comme signal faible.

```bash
ambient-transcriber sessions
ambient-transcriber session-show <ID>
```

`session-show` expose `segments`, `streams` et `events`.

## Segmentation VAD et buffering ASR (1.7)

Chaque stream possède toujours son VAD indépendant, mais **le VAD ne décide plus directement quand appeler Whisper**. Il produit des régions de parole ; un buffer ASR les regroupe ensuite afin de fournir davantage de contexte au modèle.

```toml
[audio]
vad_min_speech_ms = 300
vad_end_silence_ms = 700
vad_pre_roll_ms = 300
vad_max_segment_seconds = 30.0
stt_chunk_overlap_ms = 2000

asr_buffer_enabled = true
asr_min_chunk_seconds = 8.0
asr_target_chunk_seconds = 18.0
asr_max_chunk_seconds = 30.0
asr_flush_idle_seconds = 1.5
asr_short_flush_idle_seconds = 4.0
asr_context_overlap_ms = 2500
asr_context_max_gap_ms = 5000

speaker_context_overlap_ms = 2000
speaker_context_max_gap_ms = 5000
```

Exemple :

```text
VAD       [3 s]   [2 s]   [5 s]      [7 s]
             \      |      /           |
              \     |     /            |
ASR              [ ~12 s ]           [ ~7 s ]
                    ^                    ^
              appel unique       attend jusqu'à 4 s
```

Règles par défaut :

- à partir d'environ **18 s**, le chunk part immédiatement ;
- entre **8 et 18 s**, il attend jusqu'à 1,5 s après la dernière région VAD ;
- sous **8 s**, il attend jusqu'à 4 s afin d'essayer de récupérer davantage de contexte ;
- **30 s** reste le plafond d'entrée ASR ;
- à la fermeture d'un stream, le buffer restant est toujours flushé.

Les overlaps créés par le VAD (coupure forcée ou ancre speaker) sont retirés avant agrégation. Entre deux chunks **ASR** successifs, Ambient peut ensuite réinjecter jusqu'à 2,5 s du contexte précédent, en conservant le silence réel entre les deux appels. Ce contexte est connu par le daemon et les répétitions correspondantes sont dédupliquées après STT.

Une parole continue de 30 s reste envoyée comme une fenêtre longue ; le buffer améliore surtout les conversations faites de nombreuses petites phrases séparées par des pauses courtes.

Pour revenir exactement au comportement pré-1.7 :

```toml
[audio]
asr_buffer_enabled = false
```

### Mesurer le découpage réel

```bash
ambient-transcriber asr-stats
ambient-transcriber asr-stats --session <ID>
```

Les événements de session `asr_chunk_enqueued` et `asr_chunk_transcribed` conservent la durée fraîche, la durée réellement envoyée au provider, le nombre de régions VAD agrégées, l'overlap, l'attente du buffer, la latence provider et le realtime factor.

## Diarisation de session

Le provider conserve ses labels locaux, par exemple :

```text
chunk_123:SPEAKER_00
chunk_123:SPEAKER_01
chunk_124:SPEAKER_00
```

Ambient conserve `session_speaker` comme provenance brute, mais depuis la 1.25 ce label ne décide plus de l'identité. Chaque segment suffisamment exploitable reçoit un embedding qui peut confirmer, fusionner ou **scinder** le prior STT :

```text
label brut provider       reconnaissance acoustique       cluster session
chunk_123:SPEAKER_00  ->  voix A                         -> S1
chunk_123:SPEAKER_00  ->  voix B                         -> S2
chunk_123:SPEAKER_00  ->  voix A                         -> S1
chunk_124:SPEAKER_01  ->  voix A (match fort)            -> S1
```

Sur un segment court ou ambigu, Ambient s'abstient et conserve temporairement le label provider comme prior plutôt que de forcer un match.

Inspection et recalcul :

```bash
ambient-transcriber speaker-reconcile <ID>
ambient-transcriber speaker-map <ID>
ambient-transcriber session-show <ID>
```

`session-show` expose `session_speaker` (brut), `speaker_cluster`, `speaker_cluster_confidence`, `speaker_profile_id`, `speaker_confidence`, `speaker_match_method` et `speaker_display`. Pour nommer un cluster de session :

```bash
ambient-transcriber speaker-set <ID> S1 Alexandre
```

On peut aussi fournir un ancien label brut `chunk_N:SPEAKER_XX`; Ambient résout alors le cluster correspondant.

### Profils vocaux globaux (1.4)

Avant suppression du WAV temporaire, la 1.4 calcule localement un voiceprint CPU sur les segments diarizés suffisamment longs/propres. Plusieurs références sont conservées par profil dans SQLite ; l'audio brut n'est pas conservé pour cette fonction. Le backend intégré `portable-spectral-pitch-v1` est volontairement conservateur : il fournit un **signal de rapprochement**, pas une authentification biométrique.

```bash
ambient-transcriber speakers
ambient-transcriber speaker-show <PROFILE_ID>
ambient-transcriber speaker-name <PROFILE_ID> Alexandre
```

Un match fort peut rattacher automatiquement une nouvelle session au même profil. Un match intermédiaire reste une proposition et n'est pas fusionné silencieusement. Sans nom confirmé, l'affichage utilise `Unknown-<id>`.

Pour une session capturée avant la 1.3/1.4, `speaker-reconcile` ne peut pas recréer rétroactivement les ancres audio ni les voiceprints : l'identité globale s'améliore surtout sur les nouvelles captures.


## Transcription batch offline (1.26)

Le batch est volontairement indépendant du live. Il repart de l'audio retenu d'une session `closed`, produit ses propres segments et publie un document Markdown téléchargeable dans `session_documents`. Il ne remplace ni n'ajoute de lignes dans `segments`.

Configuration type pour exécuter Whisper local uniquement la nuit :

```toml
[batch]
enabled = true
auto_enqueue_closed_sessions = true
# Plages où le batch ne démarre que si le poste est libre.
guarded_windows = ["19:00-23:00", "07:00-09:00"]
# Plage où live/queue n'empêchent pas l'engagement d'une tranche batch.
unrestricted_windows = ["23:00-07:00"]
timezone = "local"
chunk_seconds = 300
pause_when_live_session_open = true
require_idle_processing_queue = true

[batch.stt]
backend = "local_whisper"
language = "fr"

[batch.stt.local_whisper]
model = "small"
compute_type = "int8"
beam_size = 3
word_timestamps = true
```

Une fenêtre peut traverser minuit. En mode `guarded`, le worker cède la priorité au live/à la queue entre deux tranches. En mode `unrestricted`, ces deux garde-fous sont ignorés. La clé historique `windows` reste compatible et est interprétée comme une plage guarded si `guarded_windows` est absente.

```bash
ambient-transcriber batch-status
ambient-transcriber batch-enqueue --all
ambient-transcriber batch-enqueue --session 42
ambient-transcriber batch-enqueue --session 42 --force
```

Sélection STT sans éditer le TOML :

```bash
ambient-transcriber stt-list
ambient-transcriber stt-set --scope live whisper-turbo
ambient-transcriber stt-set --scope batch whisper-small
ambient-transcriber restart
```

API UI : `GET /api/v1/stt`, `GET /api/v1/stt/models`, `PATCH /api/v1/stt`. Voir `docs/STT_SELECTION-v1.19.0.md`.

API : `GET /api/v1/batch/status`, `POST /api/v1/batch/enqueue`, `GET|POST /api/v1/sessions/{id}/batch-transcriptions`, `GET /api/v1/batch-transcriptions/{id}`. Lorsqu'un batch est terminé, `GET /api/v1/sessions/{id}/documents` retourne le document avec `mode=batch_transcript`, `filename` et `download_url`; le Markdown brut est servi par `GET /api/v1/session-documents/{document_id}/download`. Voir `docs/BATCH_TRANSCRIPTION.md` et CCR-030.

## Raffinement texte quota-aware (1.4)

`refine-session` est maintenant incrémental et idempotent. Un hash couvre le texte source, le speaker, le modèle et la version de prompt. Un segment déjà raffiné avec le même hash n'est pas renvoyé au provider.

```bash
ambient-transcriber refine-session <ID>
# retraitement intégral volontaire
ambient-transcriber refine-session <ID> --force
```

Par défaut, les requêtes regroupent jusqu'à 48 segments ou 9000 caractères. La capacité de structured output (`json_schema`, `json_object` ou prompt JSON) est mémorisée pour le couple provider/modèle afin d'éviter de répéter un appel rejeté à chaque batch. La sortie indique `eligible`, `already_current`, `batches`, `provider_calls` et `retries`.

## Résilience provider

Le provider n'est pas dans le chemin critique de capture :

```text
capture → VAD → WAV temporaire → job SQLite
                             ↓
                      provider indisponible
                             ↓
                       circuit breaker
                             ↓
                       jobs pending
                             ↓
                         probe léger
                             ↓
                          reprise FIFO
```

Par défaut : rétention audio temporaire 60 min, quota spool 256 MiB. Un dépassement/expiration crée un événement `audio_gap`.

Les erreurs 401/403, 429 avec `Retry-After`, 5xx et réseau ont des politiques distinctes.

## Raffinement texte

Configurer un modèle généraliste :

```toml
[refinement]
provider = "main"
model = "auto"
temperature = 0.0
max_completion_tokens = 4000
batch_segments = 48
batch_max_chars = 9000
max_provider_calls_per_run = 24
structured_output = true
retry_split_on_invalid_json = true
```

Puis :

```bash
ambient-transcriber refine-session <ID>
```

Le pipeline demande d'abord `response_format=json_schema`. Si l'endpoint ne le supporte pas, il essaie `json_object`, puis le prompt JSON simple. Une réponse invalide/tronquée provoque une scission pondérée par taille de texte, récursive jusqu’au segment unitaire si nécessaire. Le budget provider reste un garde-fou : s’il est atteint, la commande retourne un résultat partiel reprenable sans `--force`. **`final_text` n'est jamais écrasé** : seule la colonne `refined_text` est modifiée après validation complète du lot.

## Import audio externe

```bash
ambient-transcriber import ~/Téléchargements/appel.m4a --title "Appel"
```

FFmpeg gère notamment WAV, M4A/AAC, MP3, OGG/Opus, FLAC et les vidéos avec piste audio. L'original n'est pas supprimé.

## Recherche

```bash
ambient-transcriber search 'expression recherchée'
```

## Démarrage / supervision

```bash
ambient-transcriber enable
ambient-transcriber status
ambient-transcriber logs
```

Pause/reprise :

```bash
ambient-transcriber pause
ambient-transcriber resume
```

## Reset complet des données

```bash
ambient-transcriber reset-data
# automatisation explicite
ambient-transcriber reset-data --yes
```

La commande arrête uniquement les services Ambient qui étaient actifs, supprime SQLite/WAL/SHM, runtime/spool et samples audio speaker, recrée une base vide puis redémarre les mêmes services. `config.toml`, secrets, releases backend et UI installée sont conservés.

## Preview audio speaker — API 1.2.0

Les nouvelles captures peuvent conserver jusqu’à quelques samples WAV courts par speaker de session. Ils servent uniquement à l’identification humaine. Une preview active une gate globale d’ingestion avant de rendre le média accessible ; les frames captées pendant cette fenêtre sont jetées avant VAD/ASR. En V1, une parole réelle simultanée à la preview est donc volontairement perdue.

Voir `contracts/releases/1.2.0/release-notes.md` et la CCR-002 résolue.

## Futures mises à jour

```bash
ambient-transcriber self-update ~/Téléchargements/ambient-transcriber-vX.Y.Z.zip --sha256 '<sha256>'
```

L'updater vérifie l'archive, compile, exécute les tests, installe sous `releases/X.Y.Z`, conserve config/data, bascule `current` atomiquement et ne redémarre que les services déjà actifs.

Voir `docs/VERIFICATION_GUIDE.md`, `docs/BACKLOG.md` et `docs/ARCHITECTURE.md`.

## API métier v1 + UI production (1.6.0)

L'API reste dans ce backend et constitue la frontière publique versionnée pour une IHM indépendante. Le port local par défaut est désormais `8766`.

```bash
systemctl --user enable --now ambient-transcriber-api.service
# API
curl http://127.0.0.1:8766/api/v1/health
# Swagger
xdg-open http://127.0.0.1:8766/docs
```

Endpoints principaux : `/api/v1/sessions`, `/api/v1/sessions/{id}/transcript`, `/api/v1/speakers`, `/api/v1/search`, `/api/v1/events` (SSE).

### Installer un build UI de production

Le frontend reste un projet indépendant. Il livre un build statique ZIP contenant `ambient-ui-manifest.json`, `index.html` et ses assets.

```bash
ambient-transcriber ui-install ~/Téléchargements/ambient-transcriber-ui-v0.1.0.zip --sha256 '<sha256>'
ambient-transcriber ui-status
xdg-open http://127.0.0.1:8766/
```

Le backend sert alors le SPA sur `/` et réserve `/api/*` et `/docs` au backend. Les navigations directes comme `/sessions/42` retombent sur `index.html`. Aucun serveur Node n'est requis en production et aucun redémarrage du service API n'est nécessaire après `ui-install`.

Le contrat distribuable est dans `contracts/openapi.yaml`. Le workflow courant est désormais **OpenAPI + CCR + Contract Release** :

```bash
ambient-transcriber contract-release
```

Voir `docs/API_V1.md`, `docs/UI_HOSTING.md` et `contracts/workflow/README.md`.

## Record-only, quota provider et métriques (1.10+)

```bash
ambient-transcriber stt-pause
ambient-transcriber stt-status
ambient-transcriber stt-resume
ambient-transcriber stt-resume --force-provider
```

`stt-pause` ne suspend pas PipeWire : la capture, le VAD, le buffering ASR et le spool continuent, mais les workers ne font **aucun appel STT provider**. Les jobs pending sont protégés de l’expiration audio jusqu’à leur reprise. Le plafond disque `audio.max_temp_mb` reste le garde-fou.

Un HTTP 429 reconnu comme quota journalier épuisé crée automatiquement un état persistant `quota_exhausted`. Ambient cesse les appels/probes métier jusqu’à l’échéance estimée. `stt-resume --force-provider` permet une levée explicite si le quota a été rétabli plus tôt.

```bash
ambient-transcriber metrics
ambient-transcriber endurance-report --hours 2
```

Gestion réversible des profils speakers :

```bash
ambient-transcriber speaker-merge SOURCE TARGET
ambient-transcriber speaker-split PROFILE SESSION S1 --name "Nom"
ambient-transcriber speaker-ops --profile PROFILE
ambient-transcriber speaker-undo OPERATION_ID
```

Le merge ne détruit pas le profil source : il est marqué `merged`. L'undo refuse avec conflit si des modifications ultérieures rendent la restauration dangereuse.


## Nouveautés 1.12.0

### Sessions explicites

L'API 1.5.0 expose `POST /api/v1/sessions` (`replace_active`) et `DELETE /api/v1/sessions/{id}`. La création est coordonnée avec le daemon; la suppression nettoie les données locales tout en conservant les identités globales confirmées.

### Speakers unresolved

Un interlocuteur inconnu reste désormais local à sa session (`speaker_profile_id=null`). Ambient ne crée plus un profil global `unknown` pour chaque nouvelle voix. Les observations acoustiques sont promues vers un profil global après confirmation humaine. `GET /api/v1/speaker-duplicate-candidates` fournit des suggestions de fusion à revoir manuellement.

### Routage réseau provider

Dans `[providers.main]` : `proxy_mode = "system" | "direct" | "proxy" | "auto"`. En `auto`, Ambient tente le proxy déclaré par `proxy_url_env`, puis le direct uniquement si le transport proxy échoue; les erreurs HTTP applicatives (401/429/5xx) ne déclenchent pas de contournement.
