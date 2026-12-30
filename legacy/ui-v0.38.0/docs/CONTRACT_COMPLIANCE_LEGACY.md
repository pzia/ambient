# Conformité v0.26.2 / API 1.17.0

Baseline UI : **Ambient Transcriber API 1.17.0**, backend minimum **Ambient Transcriber 1.26.0**, SQLite v19. Le catalogue généré expose **91/91 opérations**.

> Provenance : les notes API 1.17, CCR-030, la documentation batch 1.26 et le SHA-256 officiel ont été fournis, mais pas l’archive `ambient-transcriber-api-contract-v1.17.0.zip`. Le contrat `contracts/current/openapi.*` est donc un overlay reconstruit et marqué `source_kind=reconstructed-release-notes-overlay`; il devra être remplacé par la Contract Release officielle dès que son ZIP sera disponible.

## CCR-030 — transcription batch offline

- Les six opérations API 1.17 sont capability-gated ; aucune route hors contrat n’est appelée.
- Le batch est une version alternative indépendante : aucune action UI ne remplace, ne fusionne ni n’aligne automatiquement le transcript live.
- L’enqueue d’une session n’est proposé que lorsque la session est fermée et qu’une archive audio retenue est disponible ; l’UI précise que l’exécution peut être différée par la fenêtre horaire ou la priorité live.
- L’historique des versions batch est exposé dans Session ; `force=true` est une action distincte et confirmée afin de préserver l’idempotence normale.
- Les documents `mode=batch_transcript` sont présentés séparément des documents LLM avec moteur/modèle/statut et téléchargement Markdown lorsque `download_url` est disponible.
- Le formulaire historique `POST /sessions/{id}/documents` reste limité à `conversation|summary`; aucun mode `batch_transcript` n’est inventé.
- `GET /batch/status` est projeté dans **Status → Traitement** sous forme de champs lisibles (fenêtre, pression live, STT batch, jobs récents), sans JSON brut.

## Découpage Session

- `session-documents.js` : PJ, documents LLM/batch et handlers DOM associés.
- `session-processing.js` : preview audio, rétention, retraitement, comparaison STT, continuation et handlers associés.
- `session-batch.js` : enqueue/historique batch CCR-030.
- `session-transcript.js` : rendu transcript, identité speaker, corrections/undo et mutations optimistes.
- `app.js` conserve le chargement de la Session, l’orchestration des features et les invalidations SSE.
- La preview d’archive audio passe exclusivement par le lease contractuel anti-réingestion ; aucune URL média backend absolue n’est construite.

# Conformité v0.23.0 / API 1.16.0

Contract Release active : **Ambient Transcriber API 1.16.0**, backend minimum **Ambient Transcriber 1.24.0**, SQLite v18. Le catalogue généré expose **85/85 opérations**.

## CCR-029

- `GET /api/v1/stt/routing/stats` est consommé en lecture seule, globalement dans Status et avec `session_id` dans l’onglet Audio d’une session.
- La jauge principale utilise `percentages.overflow_audio`, conformément au handoff backend.
- `overflow_words` n’est présenté comme exhaustif que lorsque `text_metrics.complete=true`; sinon la couverture est affichée explicitement.
- `overflow` désigne uniquement le provider STT de débordement, jamais le LLM de raffinement.
- Causes, transitions et événements récents sont projetés en composants UI structurés : **aucun JSON brut dans Status**.

# Conformité v0.22.0 / API 1.15.0

Contract Release active : **Ambient Transcriber API 1.15.0**, backend minimum **Ambient Transcriber 1.23.0**, SQLite v18. Le catalogue généré expose **84/84 opérations**.

## CCR-028

- `GET /api/v1/stt/hallucination-guard` est la seule nouvelle capacité consommée en v0.22.0.
- L’UI utilise uniquement une lecture read-only ; aucune mutation de politique n’est inventée.
- Les raisons contractuelles `known_whisper_hallucination` et `non_lexical_output` sont présentées comme diagnostics.
- Les compteurs, agrégats, seuils, signaux et événements récents sont rendus en composants structurés : **aucun JSON brut dans Status**.
- Un segment supprimé par le garde n’est jamais présenté comme une ligne de transcript ni comme une erreur de job.

## Correctif workspace

Le déplacement/sticky des onglets du panneau droit est purement frontend et ne modifie aucun contrat API.

# Conformité v0.20.0 / API 1.14.0

Le frontend consomme uniquement les opérations publiées dans OpenAPI 1.14.0. CCR-024/025/026/027 sont archivées comme résolues. Aucune mutation permettant de remettre une préférence de capture à `null/auto` n'étant publiée, l'UI ne l'invente pas.

# Conformité contractuelle — UI v0.19.0

Contract Release active : **Ambient Transcriber API 1.13.0**. Les fichiers fournis ne déclarent pas de minimum backend distinct ; le frontend s’appuie sur la compatibilité API et la présence des opérations OpenAPI. Le catalogue généré contient **80/80 opérations**.

## Capacités 1.12 / 1.13 consommées

- `DELETE /api/v1/sessions/{session_id}/speaker-profile-assignments/{profile_id}` : désidentification atomique d’un profil de toute une session (CCR-019).
- Upload attachments `.eml` / `message/rfc822` : extraction locale garantie des en-têtes et du corps, avec `text/plain` préféré à `text/html` (CCR-020).
- `GET /api/v1/stt/comparison-targets`, `POST/GET /api/v1/sessions/{session_id}/stt-comparisons`, `GET /api/v1/stt-comparison-jobs/{job_id}` : comparaison STT non destructive.
- `POST /api/v1/sessions/{session_id}/continue` : continuation de la même session live fermée avec audio disponible (CCR-022).
- `POST /api/v1/audio-reprocess-jobs/{job_id}/cancel` : annulation coopérative des retraitements. La demande UI initialement nommée CCR-021 est publiée côté backend comme **CCR-023** afin d’éviter une collision de numérotation.

## Sécurité UX

- Les suggestions speaker restent non autoritaires.
- Toute préécoute utilise les leases audio et la gate anti-réingestion contractée.
- Le retraitement audio impose un dry-run ; si les paramètres changent, le plan est invalidé et doit être recalculé. L’exécution utilise exactement les paramètres prévisualisés.
- Un plan destructif demande confirmation.
- L’arrêt d’un retraitement est coopératif : aucun bouton UI ne tue le daemon ou un moteur partagé.
- « Continuer cette session » n’est proposé que pour `status=closed`, `origin=live_capture` et au moins une archive audio disponible.
- La désidentification « personne absente » utilise une transaction backend unique et ne supprime jamais le profil global ni les affectations d’autres sessions.
- La comparaison STT ne modifie jamais la transcription de la session ; sans référence humaine, l’accord entre modèles n’est pas présenté comme une vérité automatique.

## Capacités locales UI

- Copier/télécharger un document Markdown est une transformation locale du contenu déjà retourné par l’API.
- La liste Sessions charge paresseusement Contexte/Résumé/Conversation et, uniquement pour les sessions fermées live, l’état audio nécessaire pour déterminer si **Continuer** est disponible.
- Les fonctions sont activées par `createCapabilities(API_CATALOG).has(method, path)` et non par endpoints supposés.


## v0.21.0 — Status sans extension contractuelle

La refonte Status n’ajoute aucun endpoint et conserve le minimum API 1.14.0. Les informations de queue restent limitées aux agrégats exposés par `GET /stt/status`, `GET /stt/routing` et `GET /metrics`; aucune liste globale de chunks/jobs STT n’est inventée. Les préférences de sources utilisent exclusivement `PATCH /capture-sources/preferences`.
