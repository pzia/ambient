# Conformité — UI v0.38.0 / API 1.29.0

Baseline active : **Ambient Transcriber API 1.29.0**, backend minimum **1.38.0**, SQLite **v25**, catalogue généré **109/109 opérations**.

La **Contract Release officielle 1.29** importée dans `contracts/current/` est la source HTTP normative. Le bundle `handoff/current/` 1.29 est conservé comme guide d’intégration et documentation backend/frontend ; il ne pilote jamais le build à la place de la Contract Release.

## API 1.29 — impact frontend

- `POST /sessions/{session_id}/documents` retourne **202** avec un `DocumentGenerationJob`; l’UI ne présente plus le clic comme une génération synchrone.
- `GET /document-jobs/{job_id}` et `GET /sessions/{session_id}/document-jobs` sont publiés ; la Session suit les jobs persistants et leurs retries.
- Les jobs post-batch automatiques `conversation` / `summary` sont rendus comme tels et peuvent apparaître sans action utilisateur.
- Les états `deduplicated` et `reused` sont conservés dans la présentation.
- CCR-065 ne crée aucune surface UI : la suppression transactionnelle des checkpoints finaux reste une responsabilité backend.


## API 1.28 — impact frontend

- **CCR-058** publie `GET /api/v1/sessions/{session_id}/transcript.md` avec `timestamps` booléen optionnel. L’UI gate l’action sur l’OpenAPI actif.
- Le téléchargement reste un export brut : aucun appel LLM, aucun `SessionDocument`, aucun changement du transcript.
- Le client conserve `Content-Disposition` pour le nom de fichier et transforme `empty_transcript`, `session_not_found`, `invalid_query` en feedback UI.
- Le fallback provider LLM du backend 1.37 ne modifie pas les payloads Résumé/Conversation.

## Attribution speaker sans cluster

La réaffectation ciblée exige uniquement `segment_ids`; `target_profile_id` peut donc être utilisé même lorsque le segment source n’a pas de `speaker_cluster`. L’UI ne conditionne plus l’action d’attribution à l’existence du cluster, mais conserve la désolidarisation comme action spécifique aux clusters existants.

## API 1.26 — impact frontend

- **CCR-056** ne modifie ni les routes ni la forme de `CaptureState`. `recording_enabled` et `live_transcription_preference` sont des intentions durables restaurées par le backend après restart ; le frontend lit l’état au bootstrap et ne substitue aucune valeur par défaut.
- **CCR-057** ajoute `local_vosk` aux enums STT existants. L’UI le traite comme un backend local sous le libellé « Vosk » et réutilise les parcours catalogue/sélection/comparaison existants.
- Aucun endpoint Vosk spécifique n’est requis ou appelé.

## Paramètres UI dans l’URL

`Status → Batch` conserve son filtre via `batch_status`. L’absence du paramètre signifie `pending,running`; les valeurs spécifiques sont filtrées contre les six statuts connus, `all` et `none` sont des formes canoniques. La mutation du filtre utilise `replaceState`, sans requête backend supplémentaire.

## CCR-055 — progression et ETA batch (API 1.25)

- `BatchTranscription` publie additivement `progress`, `audio_total_seconds`, `audio_processed_seconds`, `audio_remaining_seconds`, `eta_seconds`, `current_chunk`, `chunk_count`, `effective_rtf` et `processing_elapsed_seconds`.
- Une barre n'est rendue que lorsque `progress != null`.
- L'ETA reste masquée lorsque `eta_seconds == null` ; l'UI n'en calcule jamais localement.
- Les états `failed` et `cancelled` conservent la dernière progression retournée et ne sont jamais forcés à 100 %.
- Après reprise CCR-054, le même `batch_id` garde sa progression/checkpoints ; l'UI conserve le badge de reprise sans créer de fausse version.
- Session et Status → Batch affichent secondes/chunks/RTF/temps de calcul quand ces valeurs existent.

## Filtrage Batch v0.34

- `Status → Batch` propose une sélection multi-statut : `pending`, `running`, `cancelling`, `completed`, `cancelled`, `failed`.
- Le défaut utilisateur est **pending + running**, conformément au backlog validé.
- Le filtre est local à la vue et ne déclenche aucun endpoint non contractuel ; les compteurs reflètent les jobs présents dans `batch.status.recent`.

## CCR-046 — pagination (API 1.22, couverture complétée v0.34)

- Transcript : curseur opaque, première page `limit=200`, append sans reconstruction complète.
- Collections `limit+offset+page` : boutons « Charger la suite » pour Documents, pièces jointes, historique batch Session, historique structurel et opérations speaker globales.
- Les listes batch demandent `include_content=false` lorsque le Markdown n'est pas nécessaire.
- Les bindings des lignes ajoutées sont idempotents afin de préserver les actions après append.

## CCR-054 — reprise batch sûre (API 1.24)

- `logical_key`, `recovered_after_restart`, `recovery_count`, `recovered_at` restent exploités.
- Une reprise reste le même traitement ; les indicateurs `pending|running|cancelling` de la liste Sessions restent distincts des documents `batch_transcript` publiés.

## CCR-051 / 052 / 053 — maintenabilité backend

Ces CCR sont **N/A frontend** : modularisation daemon, frontières média/speaker partagées, CLI/tests/docs. Aucune route publique n'est ajoutée, supprimée ou renommée ; aucun contrôle UI fictif n'est créé.

## CCR-047 — cache HTTP (API 1.23)

Le client ne force pas `cache: "no-store"` sur les GET. Le navigateur suit `Cache-Control`/`ETag` et les invalidations SSE entraînent un GET/revalidation normal ; REST reste source de vérité.

## Tests de frontière

v0.34 ajoute un test de wiring qui compare les dépendances déclarées par les feature factories à leur injection depuis `app.js`, plus des smoke tests runtime de présentateurs extraits. Cela complète les régressions ciblées sur `icon`, `loadAssignableSpeakerProfiles` et `bindTranscriptAudioJumps`.
