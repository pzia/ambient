# Mémoire technique d'Ambient — non distribuée avec le nouveau produit

Ce répertoire est destiné à accélérer le développement d'Ambient 2.0 et à donner du contexte aux agents Codex. Il ne contient pas la nouvelle application. Les exigences dans `docs/` et les instructions de la racine `AGENTS.md` priment sur toute documentation ancienne.

## Provenance et intégrité

Les 451 fichiers de référence du backend et de l’UI (3 589 741 octets) ont été extraits des deux archives source mises à disposition par le mainteneur. Chaque fichier sélectionné a été comparé octet par octet à son archive d'origine ; les empreintes des blobs Git ont également été vérifiées. Les versions sont celles des archives (certains titres README historiques sont en retard sur leur propre version).

| Source | Fichiers sélectionnés | SHA-256 de l'archive source (archive non incluse) |
| --- | ---: | --- |
| ambient-transcriber-v1.38.0.zip | 346 | `2a38d504d2d75965dda74263184c7c92e257eb34ccd0d9f234422d322cc7fb43` |
| ambient-transcriber-ui-v0.38.0-project.zip | 105 | `942d5fc34249c3a6d2612c8dc3d300bf50fa708ba6f12f96532913fa9bf4e7c4` |
| albert-vosk-loop-0.4.4.zip | 43 | `d9fbb820b2592866df5047c625ba007b8ea713d0bb0eb3ab2a5d58eed4937521` |
| phone-bridge-v0.3.6.zip | 38 | `a740593cd84a50f5e922155cb835ce3bbd916b64c6dd852c62b867605e1a89d1` |

STTLoop 0.4.4 ([sources](sttloop-v0.4.4/README.md), [MIT](sttloop-v0.4.4/LICENSE)) porte le total à 494 fichiers de référence. Sur les 44 fichiers de son archive, 43 sont retenus : 41 inchangés, deux (`README.md`, `.env.example`) avec chemins personnels remplacés par `/srv/sttloop`. Le snippet de configuration propre au poste est exclu. Les modes exécutables ne sont pas reproduits.

Phone Bridge 0.3.6 porte le total à 532 fichiers de référence historiques (hors nouveaux documents). Les 38 fichiers de son archive sont conservés : 24 identiques, 10 avec 61 commentaires techniques `AMBIENT LEGACY` sans modification de logique, 4 avec adresses Bluetooth rendues fictives (profil exemple et tests). Deux documents supplémentaires détaillent la [reprise future](phone-bridge-v0.3.6/docs/AMBIENT_HANDOFF.md) et les [empreintes de provenance](phone-bridge-v0.3.6/docs/SOURCE_MANIFEST.md). Aucune licence autonome n'est incluse dans l'archive : vérifier les droits avant réutilisation ou redistribution dans une release.

Le contrat API v1.29.0 est inclus dans `backend-v1.38.0/contracts/` ; on ne duplique pas les autres copies historiques du contrat. Les fichiers sont stockés en texte, lisibles et recherchables, plutôt que sous forme de ZIP. Les modes exécutables ne sont pas reproduits.

## Navigation pour le développement

| Sujet | Références historiques à examiner (et tester avant réutilisation) |
| --- | --- |
| Capture PipeWire et provenance | [audio.py](backend-v1.38.0/src/ambient_transcriber/audio.py), [streams.py](backend-v1.38.0/src/ambient_transcriber/streams.py), [daemon_capture.py](backend-v1.38.0/src/ambient_transcriber/daemon_capture.py) |
| VAD et regroupement ASR | [vad.py](backend-v1.38.0/src/ambient_transcriber/vad.py), [asr_buffer.py](backend-v1.38.0/src/ambient_transcriber/asr_buffer.py), [hallucination_guard.py](backend-v1.38.0/src/ambient_transcriber/hallucination_guard.py) |
| STT, fournisseurs, benchmark | [stt_backends.py](backend-v1.38.0/src/ambient_transcriber/stt_backends.py), [stt_selection.py](backend-v1.38.0/src/ambient_transcriber/stt_selection.py), [providers.py](backend-v1.38.0/src/ambient_transcriber/providers.py), [reference_benchmark.py](backend-v1.38.0/src/ambient_transcriber/reference_benchmark.py) |
| Sessions, reprise et lots | [daemon_sessions.py](backend-v1.38.0/src/ambient_transcriber/daemon_sessions.py), [batch.py](backend-v1.38.0/src/ambient_transcriber/batch.py), [daemon_batch.py](backend-v1.38.0/src/ambient_transcriber/daemon_batch.py), [persistence/batch_progress.py](backend-v1.38.0/src/ambient_transcriber/persistence/batch_progress.py) |
| Stockage, rétention, migration | [storage.py](backend-v1.38.0/src/ambient_transcriber/storage.py), [persistence/schema.py](backend-v1.38.0/src/ambient_transcriber/persistence/schema.py), [retention.py](backend-v1.38.0/src/ambient_transcriber/retention.py), [data_migration.py](backend-v1.38.0/src/ambient_transcriber/data_migration.py) |
| Locuteurs et corrections | [diarization.py](backend-v1.38.0/src/ambient_transcriber/diarization.py), [speaker_recognition.py](backend-v1.38.0/src/ambient_transcriber/speaker_recognition.py), [voiceprints.py](backend-v1.38.0/src/ambient_transcriber/voiceprints.py), [segment_corrections.py](backend-v1.38.0/src/ambient_transcriber/segment_corrections.py) |
| Diagnostic, installation, update et ancien cleanup | [doctor.py](backend-v1.38.0/src/ambient_transcriber/doctor.py), [verification.py](backend-v1.38.0/src/ambient_transcriber/verification.py), [config](backend-v1.38.0/config/), [scripts](backend-v1.38.0/scripts/), [unités systemd historiques](backend-v1.38.0/systemd/) |
| REST et UI | [contrat OpenAPI historique](backend-v1.38.0/contracts/openapi.json), [CCR et exigences anciennes](backend-v1.38.0/contracts/change-requests/), [UI : API](ui-v0.38.0/src/api.js), [composants fonctionnels](ui-v0.38.0/src/features/) |
| Tests de régression | [Backend](backend-v1.38.0/tests/), [Frontend](ui-v0.38.0/tests/) |
| Documentation et décisions | [Backend](backend-v1.38.0/docs/), [Frontend](ui-v0.38.0/docs/) |

## STTLoop — apprentissage actif STT (historique, P2)

| Sujet | Sources à étudier |
| --- | --- |
| Corpus durable, segmentation, reprise | [corpus.py](sttloop-v0.4.4/sttloop/corpus.py), [pipeline.py](sttloop-v0.4.4/sttloop/pipeline.py), [db.py](sttloop-v0.4.4/sttloop/db.py), [runner.py](sttloop-v0.4.4/sttloop/runner.py) |
| Modèles local et professeur distant, quota/retry | [local_asr.py](sttloop-v0.4.4/sttloop/local_asr.py), [teacher_api.py](sttloop-v0.4.4/sttloop/teacher_api.py), [adjudicator_api.py](sttloop-v0.4.4/sttloop/adjudicator_api.py) |
| Désaccords, suggestions, validation humaine | [scoring.py](sttloop-v0.4.4/sttloop/scoring.py), [adjudicator.py](sttloop-v0.4.4/sttloop/adjudicator.py), [webapp.py](sttloop-v0.4.4/sttloop/webapp.py), [review.html](sttloop-v0.4.4/sttloop/templates/review.html) |
| Export et adaptation linguistique Vosk | [exporter.py](sttloop-v0.4.4/sttloop/exporter.py), [training.py](sttloop-v0.4.4/sttloop/training.py), [vosk_student.py](sttloop-v0.4.4/sttloop/vosk_student.py) |
| Cas de régression | [tests](sttloop-v0.4.4/tests/) |

Ce prototype illustre la sélection de clips, les désaccords entre moteurs, le GOLD confirmé humainement et le SILVER issu du professeur, ainsi que l'adaptation du modèle de langue Vosk (pas le réentraînement acoustique). Il ne prouve pas un gain de WER indépendant. Toute adaptation future exige un corpus de test distinct, une politique explicite de consentement et de rétention, et une comparaison avant promotion. Ni les appels distants ni l'archivage systématique des clips ni le scheduler historique ne constituent une décision pour Ambient 2.0. La V2 initiale exclut l'entraînement STT ; voir [ROADMAP](../docs/ROADMAP.md) et [EDITOR](../docs/EDITOR.md).

## Phone Bridge — pont HFP / PipeWire (sujet reporté)

Prototype autonome de routage d'appel téléphonique via Linux, sans enregistrement ni dépendance au transcripteur. Le mainteneur a demandé d'en archiver le code et de revenir sur son intégration ultérieurement. Ce dépôt n'active ni ne distribue Phone Bridge.

| Sujet | Références historiques |
| --- | --- |
| Guide de lecture, provenance, limites et préparation de la reprise | [AMBIENT_HANDOFF](phone-bridge-v0.3.6/docs/AMBIENT_HANDOFF.md), [SOURCE_MANIFEST](phone-bridge-v0.3.6/docs/SOURCE_MANIFEST.md), [README](phone-bridge-v0.3.6/README.md) |
| Veille au 30 décembre 2026 : projets récents, PipeWire/BlueZ, double SCO et recette de reprise | [VEILLE-2026-12-30](phone-bridge-v0.3.6/docs/VEILLE-2026-12-30.md) |
| Découverte BlueZ, profils HFP et routage des deux directions | [bluetooth.py](phone-bridge-v0.3.6/src/phone_bridge/bluetooth.py), [audio.py](phone-bridge-v0.3.6/src/phone_bridge/audio.py), [pipewire_native.py](phone-bridge-v0.3.6/src/phone_bridge/pipewire_native.py) |
| Transaction start/stop, propriété des liens, rollback et état | [bridge.py](phone-bridge-v0.3.6/src/phone_bridge/bridge.py), [config.py](phone-bridge-v0.3.6/src/phone_bridge/config.py) |
| Diagnostic double SCO, HCI, négociation codec et CVSD-only | [diagnostics.py](phone-bridge-v0.3.6/src/phone_bridge/diagnostics.py), [architecture](phone-bridge-v0.3.6/docs/ARCHITECTURE.md) |
| Tests, reste à faire et déploiement historique | [tests](phone-bridge-v0.3.6/tests/), [recette](phone-bridge-v0.3.6/docs/TESTING.md), [backlog](phone-bridge-v0.3.6/docs/BACKLOG.md), [scripts](phone-bridge-v0.3.6/scripts/) |

Résultat d'audit local de l'import : 50/51 tests réussis, le dernier bloqué par l'absence de /tmp utilisable dans le sandbox (même résultat sur l'archive originale). Pas de mesure matérielle ni d'essai de routage réel. Les traces HCI, logs et paramètres réels restent hors Git. Les enseignements sur les streams natifs HFP (à distinguer des sources/sinks Pulse), le respect de la propriété des liens et la preuve du double SCO sont utiles pour une future étude, pas des exigences V2 actuelles.

## Règles d'utilisation

- Consulter les composants par fonctionnalité, réutiliser les principes, implémentations et cas de tests pertinents après audit ; ne pas migrer en bloc l'ancien daemon HTTP, la base, la configuration, le frontend JS ou les installateurs.
- Établir la correspondance avec la nouvelle architecture et les tests P0. Le contrat REST historique n'impose ni la conservation des 109 opérations ni la compatibilité ascendante de l'API.
- Ne pas exécuter les scripts historiques sur une installation réelle. Construire, tester et distribuer la nouvelle version hors de `legacy/`. Prévoir une exclusion explicite de ce répertoire dans les builds, tests, paquets et releases.
- Le backend historique fournit une [licence MIT](backend-v1.38.0/LICENSE), conservée telle quelle. Aucune licence autonome n'a été trouvée dans le projet UI fourni ; vérifier les droits et la licence de la nouvelle distribution avant de réutiliser ou redistribuer du code UI. L'autorisation du mainteneur de publier cette mémoire n'est pas une nouvelle licence open-source.
- Les snapshots ne sont pas un produit prêt à exécuter : certains artefacts que les anciens scripts attendent ont volontairement été retirés. Pas de dépendances runtime sur ces fichiers.
- Ce dépôt est public. Aucun dump SQLite, audio, transcript utilisateur, empreinte vocale, configuration personnelle, secret, modèle ou log d'audit n'a été sélectionné. Une recherche de motifs usuels de secrets dans les fichiers retenus a été effectuée ; elle ne constitue pas un audit de sécurité exhaustif.

## Éléments volontairement écartés

Les autres archives ZIP, releases historiques encapsulées, copies répétées des contrats et handoffs anciens, workflow multi-dépôts obsolète, `dist/`, catalogues UI générés, images de marque, bytecode, caches et journaux d'audit restent hors de Git. Le contrat REST, les CCR, les types, les exemples et les tests nécessaires à la compréhension ont été conservés dans le backend. Les exemples et scripts anciens peuvent contenir des chemins illustratifs : ce ne sont pas des chemins à purger sans validation.
