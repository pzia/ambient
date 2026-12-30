# Backlog courant — Ambient Transcriber UI v0.38.0

## Ouvert

1. **Batch arrêté : ne pas le relancer automatiquement avant une plage de nuit** — backend/scheduler
   - Un arrêt utilisateur (`running → cancelling → cancelled`) doit créer une inhibition explicite de la relance automatique pour ce travail/session.
   - Cette inhibition doit rester active pendant les fenêtres `guarded` de journée et être levée à l’entrée de la prochaine fenêtre `unrestricted` (« nuit »), ou par une action explicite `Run now`.
   - La décision appartient au backend : l’UI ne doit pas simuler ce délai avec un timer local.
   - À exposer dans l’état batch avec une raison stable (ex. `manual_stop_until_unrestricted`) et, si possible, `resume_not_before` pour rendre le comportement compréhensible dans Session/Status.
   - Critère : après « Arrêter », aucun nouveau job automatique équivalent ne repart en journée ; il redevient éligible à la prochaine plage nocturne configurée.

2. **Split de session : réutiliser/découper la retranscription batch existante** — backend + contrat
   - Si la session source possède un batch `completed`, découper ses segments batch selon la même frontière temporelle que le split de session.
   - Créer sur chacune des deux sessions résultantes un état batch équivalent à « déjà traité », avec provenance/audit vers le batch source, plutôt que ré-enfiler automatiquement deux STT complets.
   - Conserver l’original sur la session source historique ; ne jamais réécrire silencieusement le batch d’origine.
   - Pour `raw_markdown`/document brut et éventuel document nettoyé, définir explicitement si le backend régénère deux documents dérivés ou marque uniquement les données batch structurées comme réutilisées.
   - Le dry-run de `POST /sessions/{id}/split` doit annoncer la stratégie (`batch_reuse`, ids dérivés, warnings/fallback) ; fallback possible vers `new_batch_required=true` si la couverture batch ne permet pas un découpage fiable.
   - Critère : après split d’une session entièrement batchée, les deux nouvelles sessions apparaissent batchées sans nouveau calcul STT et gardent une traçabilité vers le batch source.

3. **Tests navigateur / DOM**
   - renforcer les parcours pagination transcript/secondaire, cache/revalidation, Run now/cancel, split/merge, reset speaker et dialogues Speaker.

4. **Mesures de performance**
   - mesurer navigation → premier rendu, `response_bytes`, temps API et rendu DOM sur sessions courtes/longues.

5. **Coordination SSE**
   - isoler les primitives d'invalidation/coalescing sans changer REST comme source de vérité.

## Fermé dans v0.37.1

- Split de session : navigation temporelle rapide par réglette, heure directe `HH:MM:SS`, ajustements ±1/5/15 min et frontières voisines ; le select exact par segment reste disponible en repli.

## Fermé dans v0.38.0

- API 1.29 / backend 1.38 : génération documentaire asynchrone via jobs persistants, suivi des retries et affichage des jobs post-batch automatiques.
- Correctif fiche Interlocuteur : `relativeTimestamp` est injecté dans la feature au lieu d’être référencé implicitement.

## Fermé dans v0.37.0

- API 1.28 / backend 1.37 : états STT et cleanup LLM distingués, documents batch Brut/Nettoyé, polling cleanup après fin STT.
- Export Markdown brut visible aussi depuis la carte Documents.

## Fermé dans v0.36.0

- P1 Speaker : attribution ciblée d’un passage sans `speaker_cluster` vers un profil confirmé via `speaker-segment-reassignments`.
- API 1.27 / CCR-058 : export direct du transcript visible en Markdown brut, timestamps optionnels, sans LLM ni document persistant.
- Backend 1.36 : fallback provider Documents corrigé côté backend, sans changement de payload UI.

## Fermé dans v0.35.0

- Persistance URL du filtre `Status → Batch` via `batch_status`, défaut `pending + running`, presets `all`/`none`, restauration F5 et mise à jour via `history.replaceState()`.
- API 1.26 / CCR-056 : Record et préférence Live sont traités comme des intentions persistantes restaurées après restart, sans changement de schéma ni hypothèse frontend `Record ON`.
- API 1.26 / CCR-057 : support additif de `local_vosk` dans les libellés/catalogues/sélection STT existants ; aucun écran Vosk dédié.

## Fermé dans v0.34.1

- Hotfix filtre Batch : application explicite du filtre au DOM dès le binding et après chaque changement.
- Masquage robuste synchronisant attribut `hidden`, classe `is-filtered-out` et style `display:none`, avec test runtime DOM simulé.

## Fermé dans v0.34.0

- API 1.25 / CCR-055 : progression batch backend (`progress`, secondes traitées/restantes, chunks, RTF, temps de calcul, ETA quand disponible), sans estimation inventée côté UI.
- Status → Batch : filtre multi-statut local, défaut **pending + running**, presets Actifs/Tous et compteurs sur les jobs reçus.
- Pagination secondaire : « Charger la suite » pour Documents, pièces jointes, historique batch Session, historique structurel et opérations speaker globales.
- Tests runtime/wiring : validation automatique des dépendances injectées dans chaque feature factory + smoke tests des présentateurs extraits.
- Visual Kit Ambient : filtres/pagination/progression alignés sur le cobalt `#3157D5`, géométrie sharp et libellés textuels des états.

## Fermé dans v0.33.0

- API 1.24 / CCR-054 : reprise batch après restart présentée comme le même traitement (`batch_id` / `logical_key`) avec métadonnées de récupération.
- Liste Sessions : indicateur batch actif `pending|running|cancelling`, distinct des documents batch terminés et chargé en différé.

## Fermé dans v0.32.0

- CCR-046/API 1.22 : transcript paginé par curseur opaque et première page bornée.
- CCR-047/API 1.23 : cache HTTP natif, ETag/304, suppression de toute politique client globale `no-store`.
- Batch : listes légères avec `include_content=false` lorsque le Markdown n'est pas utilisé.

## Fermé dans v0.31.0

- Session : ressources latérales chargées à la demande et profils speakers globaux retirés du chemin critique.
- Status : chargement par sous-onglet ; overview légère.
- Intégration visuelle du Web Visual Kit v1.0.0 pour la marque et les états progressifs.

## Fermé précédemment

- v0.30 : CCR-041 à CCR-045 — Run now, cancel batch, reprocess explicite, merge+batch, Record/Live séparés.
- v0.29 : CCR-038 split/merge de sessions ; CCR-039 reset speaker global.
- v0.28.1 : correctif Session / modification des locuteurs (`loadAssignableSpeakerProfiles`).
