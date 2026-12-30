# CCR-038 — Édition structurelle des sessions (cut / merge)

Status: **resolved**  
Requested by: UI  
Created: 2026-09-07  
API target: **v1.20.0**  
Breaking requested: no  
Priority: P1

## 1. UX need

L’utilisateur doit pouvoir corriger la **structure des sessions** après capture lorsque la frontière de session ne correspond pas à la réalité métier :

- **couper une session en deux** à un point choisi ;
- **regrouper deux sessions** qui appartiennent en réalité à une même conversation.

Ces opérations ne doivent pas être simulées par l’UI au moyen de mutations partielles sur les segments. Elles touchent à plusieurs invariants backend : transcript, audio retenu, speakers, documents/PJ, batchs, historique, jobs et audit.

Le comportement recherché est **explicite, prévisualisable et réversible ou non destructif par défaut**.

## 2. User stories

> En tant qu’utilisateur, je veux couper une session fermée à une frontière choisie afin d’obtenir deux sessions indépendantes lorsque deux conversations ont été enregistrées dans la même session.

> En tant qu’utilisateur, je veux regrouper deux sessions compatibles afin de reconstruire une seule conversation lorsqu’une coupure technique ou une mauvaise manipulation a créé deux sessions distinctes.

> Avant toute modification structurelle, je veux voir précisément ce qui va arriver au transcript, à l’audio, aux locuteurs, aux documents et aux batchs, puis confirmer l’opération.

## 3. Current limitation

API 1.19 expose des mutations fines sur le transcript et les profils speakers, ainsi que les opérations batch, mais ne publie aucune opération permettant de modifier la frontière d’une **session entière**.

Le split manuel existant d’un segment ne répond pas à ce besoin : il modifie la segmentation interne d’une session, pas l’identité ni les frontières de la session elle-même.

L’UI ne doit donc pas :

- créer elle-même deux sessions puis recopier les segments ;
- déplacer des segments entre sessions par une suite d’appels non atomiques ;
- fusionner des transcripts uniquement côté navigateur ;
- réécrire ou concaténer des archives audio sans contrat backend ;
- déplacer automatiquement les documents ou batchs en devinant leur sémantique.

## 4. Decision requested

Créer un sous-système backend d’**édition structurelle des sessions** couvrant deux opérations distinctes : `split` et `merge`.

Les deux opérations doivent :

1. être capability-gated et additives ;
2. proposer un **dry-run** avant mutation ;
3. exposer clairement leur impact ;
4. être atomiques, ou utiliser un job transactionnel avec état explicite ;
5. conserver un audit permettant de comprendre les sessions sources et résultantes ;
6. ne jamais laisser un état partiellement déplacé observable comme succès.

## 5. Split d’une session

### 5.1 Préconditions recommandées

Le split devrait être autorisé uniquement lorsque :

- la session est `closed` ;
- aucun job de mutation/retraitement incompatible n’est `pending` ou `running` ;
- le point de coupure appartient à l’intervalle temporel de la session ;
- le backend peut déterminer sans ambiguïté l’appartenance des données situées avant/après la coupure.

Une frontière de segment est la cible UX recommandée. Le contrat peut accepter un timestamp explicite si le backend sait scinder proprement le média et les métadonnées associés.

### 5.2 Résultat attendu

Le split produit **deux sessions indépendantes** : une partie gauche et une partie droite.

Le backend doit définir explicitement :

- les nouveaux `session_id` ;
- les `started_at` / `ended_at` ;
- les titres résultants ;
- la répartition des segments et utterances ;
- la conservation des identités speakers déjà confirmées ;
- le sort des événements/métadonnées de session ;
- le sort de l’audio retenu ;
- le sort des documents/PJ ;
- le sort des batchs et de leur historique ;
- le sort des jobs encore présents ;
- l’état de la session source après succès.

### 5.3 Audio

Si l’archive audio source est encore disponible, le backend doit être la seule autorité pour créer les deux représentations audio résultantes ou leurs références temporelles.

L’UI ne doit jamais télécharger, découper puis ré-uploader l’audio pour simuler le split.

Si l’audio n’est plus disponible, le contrat doit préciser si un split **transcript-only** est autorisé et quelles fonctionnalités deviennent alors indisponibles sur les sessions résultantes.

### 5.4 Documents et batchs

Les documents générés à partir de l’intégralité de la session source ne doivent pas être silencieusement présentés comme valides pour l’une des deux nouvelles sessions.

Recommandation :

- conserver les documents historiques sur la session source/audit, ou les marquer comme héritage de la source ;
- ne pas découper automatiquement un `batch_transcript` Markdown ;
- ne pas couper/fusionner les segmentations batch existantes ;
- permettre ensuite un nouvel enqueue batch pour chacune des sessions résultantes si leur audio est disponible.

Le backend peut définir une politique plus riche, mais elle doit être explicite dans le dry-run.

## 6. Merge de deux sessions

### 6.1 Préconditions recommandées

Le merge devrait être autorisé uniquement pour des sessions :

- `closed` ;
- sans mutation incompatible en cours ;
- considérées compatibles par le backend.

Le backend doit exposer les incompatibilités plutôt que laisser l’UI les deviner.

Exemples à arbitrer :

- ordre temporel évident ou ordre explicitement choisi ;
- chevauchement temporel ;
- sources audio différentes ;
- absence d’audio sur l’une des sessions ;
- différences de périphérique/source ;
- sessions déjà issues d’un split/merge antérieur.

### 6.2 Résultat attendu

Le merge produit une **nouvelle session regroupée** ou une nouvelle révision structurelle explicitement identifiable.

Recommandation forte : ne pas réécrire destructivement l’une des deux sessions en place. Les sessions sources devraient être conservées comme historique/audit, puis marquées comme superseded/merged si le modèle backend le permet.

Le backend doit définir :

- l’ordre des deux sources ;
- les offsets temporels appliqués ;
- la conservation des identités speakers ;
- la gestion d’un éventuel chevauchement ;
- la composition de l’audio ;
- le sort des documents/PJ ;
- le sort des batchs ;
- le lien d’audit entre sources et résultat.

### 6.3 Speakers

Les identités humaines/globales déjà confirmées doivent être conservées lorsqu’elles sont compatibles.

Les labels locaux de cluster (`S1`, `S2`, etc.) ne doivent pas être considérés comme globalement identiques uniquement parce qu’ils portent le même nom dans deux sessions différentes.

Le backend doit effectuer la translation nécessaire ou conserver les références de profil global existantes sans fusion automatique de profils speakers.

## 7. Proposed contract (optional)

Cette section est une proposition UI. La Contract Release backend reste seule normative après résolution.

### 7.1 Split — dry-run

```http
POST /api/v1/sessions/{session_id}/split
Content-Type: application/json
```

```json
{
  "cut_at_ms": 1834250,
  "dry_run": true
}
```

Une variante basée sur une frontière de segment peut être préférable :

```json
{
  "before_segment_id": 812,
  "dry_run": true
}
```

Le contrat final doit choisir une représentation canonique afin d’éviter deux sémantiques concurrentes.

### 7.2 Split — réponse proposée

```json
{
  "dry_run": true,
  "source_session_id": 42,
  "cut_at_ms": 1834250,
  "left": {
    "segment_count": 118,
    "duration_ms": 1834250,
    "audio_available": true
  },
  "right": {
    "segment_count": 76,
    "duration_ms": 1219300,
    "audio_available": true
  },
  "documents_preserved_on_source": 4,
  "batch_transcriptions_preserved_on_source": 2,
  "new_batch_required": true,
  "warnings": []
}
```

Après confirmation, le même endpoint avec `dry_run:false` retourne les identifiants des sessions résultantes et l’identifiant d’opération/audit.

### 7.3 Merge — dry-run

```http
POST /api/v1/sessions/merge
Content-Type: application/json
```

```json
{
  "session_ids": [42, 43],
  "order": [42, 43],
  "dry_run": true
}
```

La V1 peut volontairement limiter le merge à **deux sessions**. Une extension N→1 pourra être discutée ultérieurement si nécessaire.

### 7.4 Merge — réponse proposée

```json
{
  "dry_run": true,
  "session_ids": [42, 43],
  "compatible": true,
  "result": {
    "segment_count": 224,
    "duration_ms": 4829200,
    "audio_available": true
  },
  "documents_preserved_on_sources": 7,
  "batch_transcriptions_preserved_on_sources": 3,
  "new_batch_required": true,
  "warnings": []
}
```

Après confirmation, `dry_run:false` retourne le nouvel `session_id` et l’identifiant d’opération/audit.

### 7.5 Audit / undo proposé

Si le modèle de données le permet :

```http
GET  /api/v1/session-structure-operations
GET  /api/v1/session-structure-operations/{operation_id}
POST /api/v1/session-structure-operations/{operation_id}/undo
```

L’undo n’est pas obligatoire pour accepter CCR-038 si le backend choisit une stratégie non destructive où les sources sont conservées et où une opération de restauration explicite est inutile. En revanche, l’audit source → résultat est obligatoire.

## 8. Expected errors proposed

```text
400 invalid_session_split_point
400 invalid_session_merge_order
409 session_not_closed
409 session_structure_busy
409 sessions_not_mergeable
409 session_structure_changed
422 session_audio_cannot_be_split
```

Les codes exacts restent à arbitrer par le backend.

Une erreur ne doit jamais être transformée en succès partiel.

## 9. UX expectations

### 9.1 Couper

Surface recommandée : **Session → Actions → Couper la session…**

Parcours :

1. sélectionner une frontière dans le transcript ;
2. afficher un repère clair avant/après ;
3. lancer le dry-run ;
4. présenter durée, nombre de segments, audio, documents et batchs concernés ;
5. afficher les avertissements éventuels ;
6. demander confirmation ;
7. exécuter ;
8. naviguer vers les deux sessions résultantes ou proposer leurs liens.

L’UI ne doit pas masquer le fait que les documents/batchs historiques peuvent rester attachés à la source et nécessiter une régénération.

### 9.2 Regrouper

Surfaces possibles :

- **Session → Actions → Regrouper avec…** ;
- ou sélection de deux sessions dans la liste puis **Regrouper**.

Parcours :

1. choisir la seconde session ;
2. montrer l’ordre proposé ;
3. afficher les éventuels chevauchements/incompatibilités ;
4. lancer le dry-run ;
5. présenter précisément les conséquences ;
6. confirmer ;
7. exécuter ;
8. ouvrir la session résultante.

## 10. Acceptance criteria

- [ ] API additive et capability-gated ; une UI 1.19 continue de fonctionner sans ces routes.
- [ ] Une session peut être coupée en deux depuis une frontière déterministe.
- [ ] Le split ne dépend pas d’une orchestration multi-appels côté frontend.
- [ ] Deux sessions compatibles peuvent être regroupées dans un ordre déterministe.
- [ ] Le merge ne suppose jamais que deux labels locaux `S1/S2` identiques représentent la même personne.
- [ ] Les identités/global speaker profiles confirmés sont conservés lorsque possible.
- [ ] L’audio est traité uniquement par le backend ; aucun découpage/assemblage média n’est effectué dans le navigateur.
- [ ] Le sort des documents/PJ est explicite dans le dry-run.
- [ ] Les batch transcripts existants ne sont ni découpés ni fusionnés silencieusement.
- [ ] Les anciennes versions batch restent auditables sur leurs sessions sources selon la politique retenue.
- [ ] Les sessions résultantes peuvent être ré-enfilées en batch lorsqu’elles disposent d’audio retenu.
- [ ] Le dry-run précède toujours une mutation réelle dans le parcours UI.
- [ ] Une mutation échoue sans état partiel observable.
- [ ] Un audit lie chaque opération aux sessions sources et résultantes.
- [ ] Les règles de chevauchement temporel sont contractées explicitement.
- [ ] L’UI rafraîchit la liste des sessions et navigue vers le résultat après succès.

## 11. Compatibility

Évolution additive. Aucun endpoint existant ne change de sémantique.

Une UI qui ne connaît pas CCR-038 continue de fonctionner comme auparavant. Une UI compatible n’affiche les actions Cut/Merge que si les opérations correspondantes sont publiées dans le catalogue OpenAPI runtime.

Le contrat final doit rester cohérent avec l’isolation historique des batchs : une opération structurelle sur les sessions ne doit pas faire passer silencieusement un ancien `batch_transcript` pour le résultat d’une nouvelle session.

## 12. Performance / volume assumptions

Les sessions peuvent contenir beaucoup de segments et plusieurs archives/documents. Le dry-run doit rester suffisamment léger pour être utilisable depuis l’UI.

Si la copie/découpe/concaténation des archives audio est coûteuse, l’exécution réelle peut devenir asynchrone à condition de publier :

- un identifiant de job/opération ;
- un état déterministe ;
- un résultat final avec les nouveaux `session_id` ;
- une stratégie de reprise/échec atomique.

## 13. Open questions

- Le split crée-t-il toujours deux nouvelles sessions, ou peut-il conserver l’ID source pour la partie gauche ? La création de deux nouvelles sessions est préférable pour un audit simple.
- Une session source doit-elle passer à un état `superseded`/`split`, ou rester `closed` avec un lien d’audit ?
- Le merge doit-il obligatoirement créer une troisième session, ou un mécanisme de révision structurelle existe-t-il déjà dans le backend ?
- Comment traiter précisément les archives audio multi-sources et les chevauchements ?
- Autorise-t-on un split transcript-only lorsque l’audio a été purgé ?
- Les PJ importées par l’utilisateur doivent-elles être copiées vers les deux moitiés, laissées sur la source, ou sélectionnées explicitement dans le dry-run ?
- Les documents générés LLM doivent-ils toujours rester sur la source et être régénérés ?
- Quelle politique d’undo est réaliste une fois de nouvelles modifications effectuées sur les sessions résultantes ?

---

---

# Backend decision

Status: resolved

## Decision

Acceptée en backend 1.29.0 / API 1.20.0. La V1 choisit une stratégie **non destructive** : split et merge créent de nouvelles sessions et conservent les sources comme audit, marquées `superseded_by_operation_id`. Le dry-run est la valeur par défaut et le parcours UI doit le présenter avant l’exécution.

Le split utilise une frontière canonique `before_segment_id`. La frontière doit être déterministe et ne peut pas traverser un autre segment actif. Un split transcript-only reste autorisé si aucune archive exploitable n’est disponible ; les avertissements et la capacité de rebatch sont explicités dans le résultat.

Le merge V1 accepte exactement deux sessions fermées, dans un ordre chronologique sans chevauchement. Il crée une troisième session. Les labels speakers locaux sont remappés par session source ; les profils globaux confirmés restent associés. Si la couverture audio n’est pas complète sur les deux sessions, la session fusionnée est volontairement transcript-only afin de ne jamais proposer un batch partiel comme complet.

Les documents, PJ et batchs historiques restent sur les sources. Aucun batch transcript existant n’est découpé ou fusionné. L’audit est persistant via `session_structure_operations`. L’undo n’est pas publié dans cette V1 car les sources sont conservées.

## Final contract

- `POST /api/v1/sessions/{session_id}/split` avec `before_segment_id`, `dry_run=true` par défaut, titres gauche/droite optionnels.
- `POST /api/v1/sessions/merge` avec deux `session_ids`, `order`, `dry_run=true` par défaut et titre optionnel.
- `GET /api/v1/session-structure-operations`.
- `GET /api/v1/session-structure-operations/{operation_id}`.
- `SessionSummary.structure_operation_id` et `superseded_by_operation_id`.
- `Segment.structure_source_session_id` et `structure_source_session_speaker` pour la provenance structurelle.

## Contract version

API **1.20.0**. SQLite **v20**.

## Released in backend

Ambient Transcriber **1.29.0**.
