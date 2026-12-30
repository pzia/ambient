## 1.29.0

- Backend 1.38.0, SQLite v25 ; contrat MINOR additif avec changement de comportement de `POST /sessions/{id}/documents` vers HTTP 202.
- Jobs documentaires persistants/asynchrones et endpoints de statut.
- Génération automatique conversation + résumé après batch final.
- Fin de rétention des checkpoints batch après finalisation.

## 1.28.0

- Batch transcript : variantes `raw` / `cleaned` persistées et visibles dans `SessionDocument.variant`.
- `BatchTranscription` expose le workflow de nettoyage LLM asynchrone/retry et les documents brut/nettoyé.
- Backend 1.37.0, SQLite v24 ; contrat MINOR additif.

## 1.27.0

- CCR-058 : nouveau `GET /api/v1/sessions/{session_id}/transcript.md` pour télécharger le transcript visible en Markdown brut, sans appel LLM ni création de `SessionDocument`.
- Paramètre `timestamps=false` pour masquer les repères HH:MM:SS.
- Backend 1.36.0, SQLite v23 inchangé ; contrat MINOR additif.

## 1.26.0

- CCR-056 : persistance durable de l’intention Record / Live à travers restart/crash/reboot, sans changement du schéma `CaptureState`.
- CCR-057 : `local_vosk` ajouté à `SttBackendId`, au catalogue des modèles et aux parcours de sélection/comparaison.
- Backend 1.35.0, SQLite v23 inchangé ; contrat MINOR additif.

## 1.25.0

- CCR-055 : `BatchTranscription` expose progression, durée audio totale/traitée/restante, ETA, chunks et RTF effectif.
- La progression repose sur des checkpoints persistés ; une reprise après restart conserve les chunks validés.
- CCR-051 à CCR-053 : refactoring interne daemon/média-speaker/CLI-tests-docs sans suppression de route publique.
- Backend 1.34.0, SQLite v23 ; contrat MINOR additif.

## 1.24.0

- CCR-054 : reprise sûre du même job batch après redémarrage, anti-duplication auto-enqueue et métadonnées de recovery.
- CCR-048 à CCR-050 : garde-fous de maintenabilité, extraction schema/db et routage API modulaire, sans changement de route publique.
- Backend 1.33.0, SQLite v22 ; contrat MINOR additif.

## 1.23.0

- CCR-047 : politiques HTTP de cache explicites, `ETag` et réponses conditionnelles `304`.
- CORS expose `ETag` et accepte `If-None-Match`.
- Backend 1.32.0, SQLite v21 inchangé ; contrat MINOR additif.

## 1.22.0

- CCR-046 : pagination cursor-based additive du transcript, pagination offset des historiques et listes batch légères via `include_content=false`.
- Backend 1.31.0, SQLite v21 inchangé ; contrat MINOR additif.

## 1.21.0

- CCR-040 : benchmark API reproductible avec p50/p95/p99, payloads et classement par p95.
- CCR-041/042 : Batch Run now et annulation/arrêt coopératif `pending|running`.
- CCR-043 : l’auto-enqueue ignore par défaut les sessions ayant déjà un batch `completed`.
- CCR-044 : les batchs `pending` ne bloquent plus un merge ; ils sont annulés puis un batch est créé sur la session fusionnée.
- CCR-045 : Record et transcription live deviennent deux contrôles indépendants avec préférence live persistante.
- Backend 1.30.0, SQLite v21 ; contrat MINOR additif.

## 1.20.0

- CCR-038 : split/merge non destructif de sessions avec dry-run, traitement média backend et audit source → résultat.
- CCR-039 : reset global speaker `acoustic|full` avec génération d’apprentissage empêchant la réinjection silencieuse des preuves pré-reset.
- Backend 1.29.0, SQLite v20 ; contrat MINOR additif.

## 1.19.0

- CCR-036 : découverte et sélection persistante du STT live/batch via API, avec catalogue UI et erreurs normalisées.
- CCR-037 : planning batch `guarded_windows` / `unrestricted_windows`, mode actif et raison de blocage observable.
- Backend 1.28.0, SQLite v19 inchangé ; contrat MINOR additif.

## 1.18.0

- CCR-031: batch UI observability, `display_name`, `config_source`, pending deletion.
- CCR-035: batch/live comparison and explicit promotion.
- Backend 1.27.0 also resolves lifecycle, auto-title and benchmark-suite CCRs.

# Contract changelog

## 1.17.0 — Ambient Transcriber 1.26.0
- Résout CCR-030.
- Transcription batch offline planifiable, indépendante des segments live, avec STT dédié et historique versionné.
- Publication du rendu comme `SessionDocument.mode=batch_transcript` et téléchargement Markdown.
- Nouveaux endpoints `/batch/*`, `/batch-transcriptions/*`, routes session batch et `/session-documents/{id}/download`.
- SQLite v19 côté backend ; contrat API MINOR additif.

## 1.16.0 — Ambient Transcriber 1.24.0
- Résout CCR-029.
- Statistiques persistantes du routage hybride : parts provider/local en audio, chunks et texte, raisons, transitions et événements récents.
- Nouveau `GET /api/v1/stt/routing/stats`; aucun changement de schéma SQLite (v18).
- Contrat API MINOR additif.

## 1.15.0 — Ambient Transcriber 1.23.0
- Résout CCR-028.
- Garde anti-hallucination Whisper conservateur avec observabilité persistante.
- Nouveau `GET /api/v1/stt/hallucination-guard`; aucun changement de schéma SQLite (v18).
- Contrat API MINOR additif.

## 1.14.0 — Ambient Transcriber 1.22.0
- Résout CCR-024, CCR-025, CCR-026 et CCR-027.
- Stockage hot/cold, sélection persistante des sources, routage STT hybride sur backlog et benchmark multi-profils Whisper reproductible.
- Nouveaux endpoints `GET /capture-sources`, `PATCH /capture-sources/preferences`, `GET /stt/routing`; extensions stockage/reprocess/comparaison STT.
- SQLite v18 côté backend ; contrat API MINOR additif.
- Nouveau défaut pour une config neuve : `capture_all_physical_microphones=false`; les valeurs explicites existantes ne sont pas modifiées.

## 1.13.0 — Ambient Transcriber 1.21.0
- Résout CCR-022 et CCR-023.
- Continuation d’une session fermée avec même session_id et coordination daemon.
- Annulation coopérative des jobs de retraitement audio avec états `cancelling` / `cancelled`.
- SQLite v17 côté backend ; contrat API MINOR additif.
- CCR-023 correspond à la demande entrante CCR-021, renumérotée pour éviter la collision avec CCR-021 déjà publié en 1.12.0.

## 1.12.0 — Ambient Transcriber 1.20.0
- Résout CCR-019, CCR-020 et CCR-021.
- Désidentification atomique profil/session, extraction locale EML, comparaison multi-modèles STT asynchrone et non destructive.
- `speech.provider_model` et registre `[speech.models.*]` permettent de conserver/nommer plusieurs cibles STT configurées.
- SQLite v16 côté backend ; contrat API MINOR additif.

## 1.11.0 — Ambient Transcriber 1.18.0
- Résout CCR-013, CCR-014, CCR-015 et CCR-018.
- Quotas provider normalisés, affectations complètes des profils speaker, retraitement de l'audio retenu avec jobs/provenance, réaffectation ciblée avec audit/undo.
- Champs de provenance de retraitement ajoutés aux segments.
- SQLite v15 côté backend ; contrat API MINOR additif.

## 1.10.0 — Ambient Transcriber 1.17.0
- Diarisation locale indépendante du STT via `sherpa_onnx`.
- `GET /api/v1/diarization/backends` et `GET /api/v1/diarization/status`.
- `/api/v1/health` enrichi avec le backend de diarisation.
- `local_moss` garde son ID stable mais expose désormais `runtime=moss-transcribe.cpp` et les métadonnées du binaire/GGUF lorsqu'il est utilisé.
- CCR-017 résolu.

## 1.9.0 — Ambient Transcriber 1.16.0
- Backends STT locaux P0 : `local_whisper` et `local_moss`, sans suppression du backend `provider`.
- `GET /api/v1/stt/backends` pour la découverte read-only des moteurs/capacités.
- `/api/v1/stt/status` et `/api/v1/health` enrichis avec le backend actif.
- CCR-016.

## 1.8.0 — Ambient Transcriber 1.15.0
- Rétention audio persistante de session, protection/libération et preview anti-réingestion.
- Observabilité read-only des emplacements de stockage persistants.
- CCR-012.

## 1.6.0 — Ambient Transcriber 1.13.0
- split manuel intra-segment multi-speaker + undo ;
- rematching itératif des speakers unresolved avec accept/reject ;
- purge contrôlée des profils speakers legacy ;
- champs de provenance/timing approximatif pour les segments split.

## 1.5.0
- création/suppression explicite des sessions (CCR-007) ;
- suggestions de profils speakers dupliqués ;
- observabilité de la route réseau provider ;
- speakers non résolus conservés session-local sans création automatique de profil global.

## 1.4.0
- Session attachments and local text extraction.
- Markdown session documents (`conversation`, `summary`).
- Non-authoritative LLM speaker identity suggestions.
- Cross-device speaker scoring / anti-drift safeguards.

## 1.2.0 — 2026-08-21
- Preview audio speaker isolée avec lease, Range HTTP et exclusion capture coordonnée (CCR-002).

## 1.1.0 — Ambient Transcriber 1.8.0
MINOR backward-compatible. Résout CCR-001 : ajout de `DELETE /api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}`, de `SessionSpeaker.rejected_profile_ids` et des contraintes négatives persistantes empêchant la reproposition automatique immédiate d'un profil explicitement rejeté.

## 1.0.1 — Ambient Transcriber 1.6.0
Patch backward-compatible : port local documenté par défaut `8766`, hébergement UI production sur la même origine documenté séparément, et workflow officiel `OpenAPI + CCR + Contract Release`. Aucun changement de forme des endpoints `/api/v1`.

## 1.0.0 — Ambient Transcriber 1.5.0
Premier contrat public `/api/v1` pour un frontend indépendant : sessions, transcripts segments/utterances, speakers globaux, association speaker de session -> profil global, recherche, SSE, pause/resume et erreurs normalisées.
