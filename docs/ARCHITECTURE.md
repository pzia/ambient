
# Architecture technique

## 1. Monorepo et frontières

Structure cible proposée :

    ambient/
      backend/
        src/ambient/
          capture/        # PipeWire, PCM, VAD, sessionisation
          stt/            # registres, adaptateurs, normalisation
          speakers/       # diarisation, profils, apprentissage vocal
          transcript/     # modèle documentaire, parseur, réconciliation
          sessions/       # cycle de vie, metadata, édition structurelle
          jobs/           # queue persistante, priorité, reprise
          providers/      # HTTP OpenAI-compatible, quotas
          documents/      # exports, résumés, pièces jointes
          storage/        # repositories SQLite, blobs audio, rétention
          diagnostics/    # checks, métriques, redaction et bundle
          api/            # FastAPI, Pydantic, SSE
          mcp/            # façade REST via SDK MCP
          cli/            # ambient
        tests/
        pyproject.toml
        uv.lock
      frontend/
        src/              # Vue 3, TypeScript, CodeMirror 6
        tests/
        package.json
        package-lock.json
      contracts/          # OpenAPI exporté/généré, types client
      models/             # manifestes de versions, licences, checksums
      deploy/             # install, cleanup, systemd, release/update
      docs/
      .github/workflows/

Le cœur expose ses services métier via interfaces typées. REST et CLI sont des adaptateurs ; MCP dépend de REST, pas de SQLite. La génération OpenAPI dérive de FastAPI/Pydantic : fichier JSON/YAML versionné et vérifié par CI, client TypeScript généré. Éviter les contrats dupliqués maintenus à la main. Le backend peut fonctionner sans frontend ; le build UI statique est fourni dans la même release et servi sur la boucle locale, même origine.

Python 3.14 est la cible proposée avec validation des dépendances ; si un runtime impose une version différente, isoler le worker au lieu de contraindre tout le cœur. uv locké, pytest, Ruff, contrôle de types. HTTPX pour providers. Python orchestre ; les calculs intensifs doivent être isolés et exécutés dans runtimes natifs mesurés. Pas de changement de langage global sans benchmark.

## 2. Processus et données

- ambient-core.service : capture continue, sessionisation, scheduler, transactions d'écriture métier, supervision des workers. Les workers ne détiennent pas de transactions SQLite pendant l'inférence.
- ambient-api.service : API, UI statique et SSE réactifs, appels au cœur ou services transactionnels partagés ; les mutations passent par les mêmes invariants métier. Choisir et documenter un mécanisme IPC unique pour les commandes nécessitant le daemon. Les lectures SQLite sont locales et transactionnelles, avec WAL.
- ambient mcp : processus à la demande via stdio ; appels au REST local, lecture seule par défaut.
- STT et diarisation : workers enfants persistants tant que justifié, isolés par processus et budget CPU/mémoire ; protocole JSONL/stdio ou socket Unix versionné. Audio sous chemins contrôlés ou flux PCM ; ne jamais interpoler de commande shell. Pas de processus lourd dans l'API. La persistance entre extraits et le déchargement après inactivité sont mesurés dans #77.
- systemd utilisateur surveille les services ; Nice/cgroups et limites adaptables sans casser la capture. Séparer exécution API et inférence.

Python asyncio pour I/O, timers, IPC et HTTP ; thread/process dédié pour opérations bloquantes. La priorité se décide côté backend. Un worker lourd doit rendre les ressources rapidement ; fenêtre courte/checkpoint/annulation coopérative et arrêt propre, kill du seul worker après délai borné si nécessaire.

## 3. Pipeline audio et STT

    PipeWire -> PCM par source -> VAD + archive/spool durable
                                     |
        TinyASR streaming <----------+------> queues de consolidation
        (partiels révisables)                  Nano -> 2B opportuniste
                                     |
                      normalisation : mots, temps, confiance, source
                                     |
                      diarisation / embeddings / déduplication
                                     |
                     révisions moteur + réconciliation éditoriale
                                     |
                      document textuel canonique + index + événements

La capture ne dépend ni de l'état d'un provider ni de l'UI. Tout chunk durable référencé par un job est protégé jusqu'à résolution selon politique de stockage; audio via identifiants immuables et temps relatifs en échantillons ou ms avec référence de source.

Le prototype de timeline multi-sources et de réconciliation #108 est spécifié dans [ADR-0108](ADR-0108-timeline-reconciliation.md). Il étend `AudioReference` par des TimeMaps et conserve les Runs, hypothèses et propositions dans un schéma JSON versionné, sans changer le schéma SQL de l'updater.

Interface STT commune : capabilities (streaming, horodatage mot, langues, confiance, contraintes audio, temps max, runtime, révision), start/append/end stream lorsque supporté, transcribe_file, health, cancel/release. Normaliser vers une structure avec identifiants de job/session/source, offset, mots/segments, heures et qualité d'alignement. Ne pas inventer de timestamps ou de scores absents. Tests de contrat sur fichiers audio synthétiques/librement utilisables et fixtures déterministes. VAD et réassemblage avec offset/déduplication vérifiés.

Profils : tinyasr-fr-int4, cohere-nano, cohere-2b, whisper-turbo-reference. Candidats à valider :
- TinyASR : https://github.com/dkaraush/tinyasr et https://huggingface.co/TelegramMessenger/TinyASR
- Cohere : https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano et https://huggingface.co/CohereLabs/cohere-transcribe-2.0
- Runtimes CPU candidats : https://github.com/CrispStrobe/CrispASR et https://github.com/nyosegawa/speech.cpp
- Diarisation : https://github.com/k2-fsa/sherpa-onnx ; évaluation diarisation/alignement dans #91.
- Référence Whisper : https://github.com/SYSTRAN/faster-whisper
- Candidats expérimentaux, non activés par défaut : TranscribePsy (#71) et Parakeet TDT 0.6B v3 (#87), à arbitrer avec le protocole #90.

Les capacités de timestamps dépendent du runtime, non seulement des poids. Certaines conversions Cohere GGUF llama.cpp ne fournissent pas les timestamps mot ; ne pas les retenir pour un chemin nécessitant alignement précis sans aligner explicite. Benchmark comparatif sur français et RAM/CPU avant sélection par défaut. Ne pas charger Nano + 2B simultanément sans mesure ; décharger le 2B dès nécessaire. Les runtimes n'effectuent aucun téléchargement automatique au démarrage ; asset manifest verrouillé, téléchargement explicite au setup/update, vérification checksum et licence.

## 4. Travaux persistants et préemption

Une infrastructure de jobs partagée, avec types et handler distincts : stt_consolidate, stt_precision, diarize, reprocess, summary, cleanup_text, document_generation, export et autres. États pending/running/paused/cancelling/cancelled/completed/failed/retry_wait. Identité logique idempotente par input/version/profil, claim atomique, lease/heartbeat, checkpoint en petits morceaux, retries bornés ou configurés, backoff, timeout et reprise après crash. Garder les checkpoints utiles jusque commit réussi ; libérer les temporaires ensuite.

Ordre de priorité : capture/sauvegarde édition, TinyASR, API, consolidation Nano, tâches interactives explicites selon budget, 2B/LLM de fond. CPU/RAM, pression active, alimentation secteur, input idle et file de capture gouvernent l'admission. Sur batterie ne lancer que capture et TinyASR pour les moteurs STT. Définir délai cible de préemption mesurable (proposition ≤ 5 s à valider sur matériel) et ne pas attendre une retranscription complète. Si le plafond audio local est approché : alerte, purge éligible, arrêt contrôlé quand nécessaire. La calibration automatique est suivie dans #92 et sa validation matérielle dans #89. Les réservations atomiques et la préemption provisoire des processus moteurs sont spécifiées dans [ADR-0092](ADR-0092-global-resource-budget.md).

## 5. Persistance et recherche

SQLite locale WAL/FTS5, migrations SQL versionnées, connexions explicites, foreign keys, transactions courtes. Pas de DB sur USB. Repositories séparés par domaine, pas de fichier storage.py monolithique. Modèle conceptuel :

- sessions, sources, audio_assets (source, durée, checksum, emplacement relatif/volume, pin, état, rétention)
- stt_runs / stt_words ou segments (texte originel, provenance, modèles, timestamps, version)
- documents / document_revisions, document_operations (append, replace, correction annotations)
- passage_anchors (liens entre stable span, source, times, tokens, révision)
- speaker_profiles, confirmed_assignments, embeddings versionnés et observations
- tags, user_annotations, glossary_observations (#94)
- jobs, checkpoints, audit_events et runtime_state
- exports, attachments, provider/model config et métriques

Le document textuel canonique et les corrections sont le contenu utilisateur ; le brut STT reste distinct. FTS sur le texte visible et annotations, filtres session/speaker/tag/date. Éviter un moteur vectoriel obligatoire. Documents et audio sur fichiers, identifiants relatifs stables ; une migration physique ne doit pas casser les ancrages.

## 6. REST et événements

REST versionnée /api/v1 avec schémas validés, pagination, erreurs structurées et idempotency keys selon mutation. Exemples de familles (noms finaux à implémenter dans OpenAPI) :

- /health, /status, /diagnostics, /metrics
- /capture/state, /capture/sources
- /sessions, /sessions/{id}, /sessions/{id}/transcript, /sessions/{id}/transcript/operations
- /sessions/{id}/passages, /sessions/{id}/audio/preview, /sessions/{id}/revisions
- /speakers, /glossary, /tags, /search
- /jobs, /models, /providers, /settings, /storage, /documents
- /events : SSE avec identifiant monotone/reprise Last-Event-ID ; events append, partial, operation, job, session, health. REST resynchronise sur lacune de séquence.

Les modèles de réponses de succès et les règles de compatibilité documentée sont spécifiés dans [ADR-0096](ADR-0096-rest-response-models.md).

Édition optimiste basée sur révision et opérations précises, jamais remplacement global sur SSE. API retourne révision/ack/changes/conflict. Voir EDITOR.md. REST et UI ne publient aucun chemin de système de fichiers arbitraire, clé secrète ou audio non autorisé. L'API est liée à loopback exclusivement ; contrôler Host/Origin et requêtes de mutation (protection CSRF/session locale ou bearer de portée limitée) même en local. Pas de CORS permissif ni d'accès LAN.

## 7. Providers et MCP

Providers OpenAI-compatible : base_url normalisée (éviter /v1/v1), api_key facultative pour serveur local selon politique, temps limites, mapping des formats, découverte /models et capacités, circuit breaker, retries et quotas, limites de contexte et sortie, HTTPX. /audio/transcriptions et /chat/completions sont indépendants. Modèles et tâches référencent des IDs. Provider distant seulement avec permission par usage et information claire sur le contenu transmis. No automatic external failover by default. LLM conversationnel distant, pas d'installation d'un moteur local de chat. La correction LLM conservatrice et ses propositions réversibles sont encadrées dans #95.

MCP : SDK Python officiel https://github.com/modelcontextprotocol/python-sdk, version testée verrouillée. Local stdio via ambient mcp ; tools read-only list_sessions, search_transcripts, get_transcript, get_passage, list_speakers, get_summary, get_documents, get_annotations, get_tags, get_status, get_diagnostics. Ressources avec URI stable si utile. Respecter pagination/limites, citations/ancres avec session et temps. API de corrections proposées facultative, avec validation utilisateur et autorisation explicite. Pas d'accès brut aux secrets, pas de commandes shell arbitraires, pas d'upload automatique au client externe. Garder stdout réservé au protocole ; logs stderr/journald.

## 8. Documentation et tests

Code typé, tests de domaine déterministes, tests de contrat REST et MCP, test navigateur réel (autosave, édition live, sélection, scroll, undo), test audio réel séparé sur Ubuntu 26.04. Journaux JSON, ID session/job/version sans transcript, rapport expurgé. ADR pour les choix qui évoluent. Installer et mettre à jour le backend + UI + contrat ensemble. Le renforcement de la supervision, des journaux et du typage REST est suivi dans #96 ; la campagne matérielle dans #89.
