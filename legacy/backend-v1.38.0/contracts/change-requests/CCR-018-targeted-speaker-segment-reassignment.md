# CCR-018 — Réaffectation ciblée d’un passage à un autre speaker de session

Status: resolved  
Requested by: UI / user workflow  
Created: 2026-09-01  
API target: 1.11.0  
Backend target: 1.18.0  
Breaking requested: no  
Priority: P1  

## 1. UX need

Permettre de corriger un cas où plusieurs passages déjà distincts dans le transcript sont rattachés au même `speaker_cluster`, alors qu’ils correspondent en réalité à des personnes différentes.

Exemple :

```text
S1 : Bonjour, je vais présenter le premier point.
S1 : Je ne suis pas d’accord avec cette conclusion.
```

Si le second passage correspond en réalité à une autre personne, l’utilisateur doit pouvoir corriger **uniquement ce passage** sans réattribuer l’ensemble du cluster `S1`.

## 2. Current limitation

Le contrat actuel permet :

- d’associer un `speaker_cluster` entier à un profil global via `POST /api/v1/sessions/{session_id}/speaker-matches` ;
- de désidentifier un `speaker_cluster` entier via `DELETE /api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}` ;
- de scinder manuellement **un segment unique contenant plusieurs speakers** via `POST /api/v1/segments/{segment_id}/split`.

Il n’existe pas de mutation permettant de détacher une sélection de segments déjà distincts d’un cluster existant pour les rattacher à un autre speaker de session.

Le `segment split` ne doit pas être détourné pour ce besoin : il sert à découper le contenu d’un même segment en plusieurs parties et peut produire des timings approximatifs.

## 3. Requested capability

Ajouter une opération permettant de réaffecter un ou plusieurs segments existants d’une session :

- à un autre `speaker_cluster` existant ;
- à un nouveau cluster manuel de session ;
- éventuellement directement à un `speaker_profile_id` global confirmé ;
- ou à un speaker local non identifié.

L’opération ne doit modifier que les segments explicitement sélectionnés.

Tous les autres segments du cluster source doivent rester inchangés.

## 4. Proposed UX

Depuis une utterance ou un passage du transcript :

```text
Catherine : ...
    ↳ Ce passage est une autre personne…
```

L’UI propose ensuite :

- un profil confirmé déjà présent dans la session ;
- un autre profil global existant ;
- `Non identifié`;
- éventuellement `Nouveau profil…`.

L’utilisateur doit voir clairement que l’action porte sur **ce passage uniquement** et non sur toutes les occurrences du speaker courant.

Après validation :

- le transcript est mis à jour localement ;
- le scroll est conservé ;
- les autres passages du cluster source restent inchangés ;
- l’opération apparaît dans l’historique des corrections ;
- un undo est proposé lorsqu’il reste sûr.

## 5. Proposed contract

Une forme possible serait :

```http
POST /api/v1/sessions/{session_id}/speaker-segment-reassignments
```

Exemple de requête :

```json
{
  "segment_ids": [1234, 1235],
  "target_speaker_cluster": null,
  "target_profile_id": 42
}
```

Sémantique proposée :

- `segment_ids` : liste non vide de segments visibles appartenant à la session ;
- `target_speaker_cluster` :
  - cluster de session existant si renseigné ;
  - `null` pour demander au backend un nouveau cluster manuel `Mx` ;
- `target_profile_id` :
  - profil global existant à confirmer pour le cluster cible ;
  - `null` pour laisser le nouveau speaker en état local/unresolved.

Le backend peut choisir une autre forme de route ou de payload si elle reste équivalente sur le plan métier.

## 6. Backend invariants

L’opération doit :

1. vérifier que tous les `segment_ids` appartiennent à la même session ;
2. refuser les segments superseded ou non visibles ;
3. ne modifier que les segments explicitement sélectionnés ;
4. conserver le texte et les timestamps des segments ;
5. créer un cluster manuel indépendant si aucun cluster cible n’est fourni ;
6. rattacher les segments au profil global demandé uniquement comme **confirmation humaine** ;
7. ne jamais entraîner de fusion automatique de profils globaux ;
8. mettre à jour les agrégats speakers de session ;
9. préserver les contraintes négatives existantes ;
10. produire une opération auditée avec identifiant opaque ;
11. permettre un undo tant qu’aucune correction ultérieure incompatible n’a modifié les segments concernés.

## 7. Cluster source after reassignment

Après déplacement des segments :

- si le cluster source contient encore d’autres segments, il reste inchangé ;
- si le cluster source ne contient plus aucun segment visible, il peut disparaître des agrégats courants de session ;
- son historique/audit reste conservé.

L’identité globale associée au cluster source ne doit pas être modifiée pour ses autres segments.

## 8. Target cluster behavior

### Existing cluster

Si `target_speaker_cluster` désigne un cluster existant, les segments sont rattachés à celui-ci.

Si `target_profile_id` est également fourni, il doit être cohérent avec l’identité déjà confirmée de ce cluster ou être traité comme une correction humaine explicite selon les règles existantes.

### New manual cluster

Si `target_speaker_cluster = null`, le backend crée un cluster manuel stable de type `Mx`.

Le cluster ainsi créé doit être exposé par les APIs de transcript et de speakers de session comme tout autre cluster.

### Direct profile assignment

Si `target_profile_id` est fourni, l’association est une décision humaine de première classe et doit bénéficier des mêmes garanties que `speaker_match_method=user-confirmed`.

## 9. Audit / undo

Chaque opération doit créer une entrée auditée, par exemple :

```json
{
  "operation_id": "opaque-id",
  "operation_type": "segment-speaker-reassignment",
  "session_id": 12,
  "segment_ids": [1234, 1235],
  "source_speaker_cluster": "S1",
  "target_speaker_cluster": "M3",
  "target_profile_id": 42,
  "undo_available": true
}
```

Un endpoint d’undo dédié ou une extension cohérente du mécanisme d’opérations existant est attendu.

L’undo doit être idempotent.

Il doit retourner un conflit si une correction ultérieure rend le retour à l’état précédent ambigu ou dangereux.

## 10. Error behavior

Erreurs normalisées suggérées :

- `400 invalid_session_id`
- `400 invalid_segment_ids`
- `400 mixed_session_segments`
- `404 session_not_found`
- `404 segment_not_found`
- `404 speaker_cluster_not_found`
- `404 speaker_profile_not_found`
- `409 segment_superseded`
- `409 speaker_reassignment_conflict`

Toutes les erreurs doivent conserver le format normalisé avec `error.code` et `request_id`.

## 11. Events / invalidation

Après mutation réussie, le backend doit invalider au minimum :

- `transcript.changed`
- `speakers.changed`

Le SSE reste un mécanisme d’invalidation : le frontend peut appliquer une mise à jour locale optimiste puis réconcilier les ressources via REST.

## 12. Acceptance criteria

### Cas A — Deux passages distincts mal regroupés

État initial :

```text
S1 : Bonjour.
S1 : Je ne suis pas d’accord.
S1 : Merci.
```

L’utilisateur sélectionne uniquement le second passage et l’attribue à `Jean`.

Résultat attendu :

```text
Catherine : Bonjour.
Jean      : Je ne suis pas d’accord.
Catherine : Merci.
```

Les premier et troisième passages ne doivent pas être modifiés.

### Cas B — Speaker local non identifié

Un passage de `S1` est détaché sans profil cible.

Résultat attendu :

```text
S1 : Bonjour.
M1 : Je ne suis pas d’accord.
S1 : Merci.
```

`M1` reste `session-local / unresolved`.

### Cas C — Attribution directe à un profil global

Le passage sélectionné est détaché de `S1` et affecté à un profil global confirmé.

Seuls les segments sélectionnés reçoivent cette identité.

### Cas D — Undo

L’utilisateur annule l’opération.

Les segments retrouvent leur cluster et leur identité précédents, sauf conflit explicite dû à une correction ultérieure.

## 13. Non-goals

Cette CCR ne demande pas :

- de rescinder le texte d’un segment ;
- de recalculer automatiquement la diarisation ;
- de fusionner ou supprimer un profil global ;
- de modifier tous les segments du cluster source ;
- d’effectuer une décision d’identité automatique.

Le cas « deux personnes à l’intérieur d’un même segment » reste couvert par le contrat existant de `segment split`.


## 14. Resolution 1.18.0

Implémenté avec mutation ciblée, clusters manuels stables, audit, undo idempotent et invalidation SSE.
