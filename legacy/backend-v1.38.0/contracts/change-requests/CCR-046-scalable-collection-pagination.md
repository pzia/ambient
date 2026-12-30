# CCR-046 — Pagination des collections volumineuses et scalabilité du transcript

Status: **resolved**  
Requested by: UI  
Created: 2026-09-08  
API target: **v1.22.0**  
Breaking requested: **no**  
Priority: **P2**

## 1. UX need

L'ouverture d'une session longue ne doit pas imposer au client de télécharger et matérialiser l'intégralité des collections associées avant d'afficher le premier écran.

Le besoin immédiat est le **transcript**, dont le volume croît directement avec la durée de la session. Le même problème existe, à une échelle différente, pour plusieurs historiques et collections persistantes qui s'accumulent au fil du temps.

L'objectif n'est **pas de paginer mécaniquement toutes les réponses contenant un tableau**, mais d'établir une règle contractuelle cohérente pour les collections **non bornées ou historiquement croissantes**.

## 2. User stories

> En tant qu'utilisateur, je veux ouvrir rapidement une session longue et commencer à lire les premières lignes pendant que la suite du transcript est chargée progressivement.

> En tant que client API, je veux pouvoir parcourir une collection volumineuse sans devoir la charger entièrement et sans être limité à un `limit` sans mécanisme de continuation.

> En tant qu'exploitant, je veux que le temps et la mémoire nécessaires au premier écran d'une session ne croissent pas linéairement avec la taille totale de son transcript.

## 3. Current limitation

API 1.21 possède déjà un contrat de pagination `limit + offset + Page` sur certaines collections, notamment :

- `GET /api/v1/sessions` ;
- `GET /api/v1/speakers` ;
- `GET /api/v1/speakers/{profile_id}/assignments`.

Mais le contrat n'est pas homogène :

1. `GET /api/v1/sessions/{session_id}/transcript` retourne la totalité de `items[]` et ne propose aucune pagination ;
2. plusieurs historiques exposent seulement `limit`, sans `offset`, curseur ou métadonnée permettant de poursuivre ;
3. plusieurs collections persistantes par session sont intégralement retournées ;
4. les petits catalogues et snapshots utilisent également des tableaux, mais leur cardinalité est intrinsèquement bornée et ne justifie pas une pagination.

Un simple `limit` n'est pas une pagination si le client ne peut pas demander de manière déterministe la page suivante.

## 4. Decision requested

### 4.1 Ne pas paginer toutes les API

Adopter la règle suivante :

> Une collection doit être paginable lorsque sa cardinalité peut croître sans borne pratique avec la durée d'une session, le nombre de sessions ou l'historique d'utilisation.

Ne pas imposer de pagination aux petits référentiels, inventaires et snapshots dont la taille est naturellement bornée.

### 4.2 Deux mécanismes compatibles

Conserver le mécanisme existant **offset pagination** pour les collections relationnelles/historiques simples :

```text
limit + offset + Page { limit, offset, total }
```

Introduire une **pagination par curseur opaque** pour le transcript, car :

- il est ordonné temporellement ;
- sa taille peut devenir très importante ;
- la vue `utterances` est dérivée dynamiquement des segments ;
- un `OFFSET N` élevé ne doit pas obliger le backend à reconstruire ou sauter une quantité croissante de données ;
- le calcul d'un `total` exact des utterances peut lui-même exiger de consolider tout le transcript.

Les deux mécanismes peuvent coexister dans l'API : le but est la scalabilité, pas l'uniformité artificielle.

## 5. Priorité 1 — Transcript paginé

### 5.1 Endpoint existant

```http
GET /api/v1/sessions/{session_id}/transcript
```

Conserver les paramètres existants :

- `view=utterances|segments` ;
- `include_duplicates` ;
- `max_gap_ms`.

Ajouter :

```text
limit   integer, défaut recommandé 200, max recommandé 500
cursor  string opaque, optionnel
```

### 5.2 Compatibilité

Pour rester additive :

- **sans `limit` ni `cursor`**, API 1.22 peut conserver le comportement API 1.21 et retourner le transcript complet ;
- les nouveaux clients utilisent explicitement `limit` ;
- une future version majeure pourra éventuellement supprimer le mode non borné après dépréciation.

Le backend peut décider de définir un `limit` par défaut dès 1.22 uniquement s'il considère la modification acceptable pour les clients existants ; ce CCR ne demande pas ce changement cassant.

### 5.3 Réponse proposée

Ajouter une métadonnée `page` sans modifier `items` :

```json
{
  "session_id": 42,
  "view": "utterances",
  "items": [
    "..."
  ],
  "page": {
    "limit": 200,
    "next_cursor": "opaque-token",
    "has_more": true
  }
}
```

Nouveau schéma proposé :

```text
CursorPage
- limit: integer
- next_cursor: string | null
- has_more: boolean
```

`total` n'est **pas obligatoire** pour une page cursor-based.

### 5.4 Ordre et stabilité

Le contrat final doit définir un ordre déterministe.

Recommandation :

```text
started_at_ms ASC, puis identifiant source stable ASC
```

Le curseur est **opaque pour le client**. L'UI ne doit pas reconstruire ni modifier sa valeur.

Une mutation/SSE peut invalider la représentation visible du transcript. Le client reste autorisé à repartir du premier curseur après invalidation ; le contrat n'a pas besoin de garantir un snapshot transactionnel éternel d'une session live.

### 5.5 Invariant spécifique `view=utterances`

La pagination ne doit **jamais créer artificiellement deux utterances uniquement parce qu'une frontière de page a été atteinte**.

Si deux segments situés de part et d'autre d'une frontière physique de lecture satisfont encore les règles de consolidation (`speaker/source/max_gap_ms`), le backend doit :

- lire le look-ahead minimal nécessaire ;
- retourner l'utterance logique complète ;
- positionner le `next_cursor` après le dernier segment source consommé par cette utterance.

Autrement dit : **la pagination doit être transparente pour la sémantique de consolidation**.

### 5.6 `view=segments`

Pour `view=segments`, le backend doit pouvoir appliquer la limite au niveau de la requête/range sous-jacente et ne pas charger tous les segments de la session en mémoire avant de découper la réponse.

## 6. Priorité 2 — Collections historiques à rendre réellement paginables

Les endpoints suivants doivent être examinés et, lorsque leur source est persistante/non bornée, compléter le contrat existant avec `limit + offset + page` :

| Endpoint API 1.21 | État actuel | Demande |
|---|---|---|
| `GET /api/v1/search` | `limit` seulement | ajouter `offset` + `page` |
| `GET /api/v1/speakers/{profile_id}/samples` | `limit` seulement | ajouter `offset` + `page` |
| `GET /api/v1/speaker-operations` | `limit` seulement | ajouter `offset` + `page` |
| `GET /api/v1/sessions/{id}/attachments` | non paginé | ajouter `limit`, `offset`, `page` |
| `GET /api/v1/sessions/{id}/documents` | non paginé | ajouter `limit`, `offset`, `page` |
| `GET /api/v1/sessions/{id}/segment-splits` | non paginé | ajouter pagination si historique persistant |
| `GET /api/v1/sessions/{id}/audio/reprocess-jobs` | `limit` seulement | ajouter `offset` + `page` |
| `GET /api/v1/sessions/{id}/speaker-segment-reassignments` | `limit` seulement | ajouter `offset` + `page` |
| `GET /api/v1/sessions/{id}/stt-comparisons` | `limit` seulement | ajouter `offset` + `page` |
| `GET /api/v1/sessions/{id}/batch-transcriptions` | non paginé | ajouter `limit`, `offset`, `page` |
| `GET /api/v1/session-structure-operations` | `limit` seulement | ajouter `offset` + `page` |

Le backend doit confirmer la cardinalité et le coût réel de chaque endpoint avant publication. Cette table est une **liste de candidats issue du contrat API 1.21**, pas une obligation de paginer une source que le backend sait strictement bornée.

### 6.1 Endpoints déjà paginés

Ne pas changer sans besoin particulier :

- `GET /api/v1/sessions` ;
- `GET /api/v1/speakers` ;
- `GET /api/v1/speakers/{profile_id}/assignments`.

Le schéma `Page {limit, offset, total}` existant reste la convention pour cette famille.

## 7. Collections à ne pas paginer par défaut

Sauf preuve de volume contraire, conserver des réponses complètes pour les snapshots/référentiels bornés, par exemple :

- `/health`, `/status`, `/metrics` ;
- `/stt`, `/stt/models`, `/stt/backends`, `/stt/status` ;
- `/diarization/backends`, `/diarization/status` ;
- `/capture-sources`, `/capture/state` ;
- `/provider-quotas` ;
- `/batch/status` : `recent` reste un snapshot borné piloté par le backend ;
- speakers observés dans **une** session ;
- suggestions courantes d'identité/rematch d'une session ;
- petits inventaires de targets/backends.

Une pagination ici n'apporterait généralement aucun gain significatif et complexifierait les clients.

## 8. Projection / poids des éléments

La pagination ne suffit pas si chaque élément de liste embarque un contenu potentiellement lourd.

Le backend doit vérifier que les endpoints de **liste** ne matérialisent pas inutilement des blobs/contenus complets lorsqu'une fiche détail existe déjà.

En particulier, vérifier les listes :

- documents de session ;
- batch transcriptions.

Si leur implémentation charge aujourd'hui le Markdown complet pour chaque ligne alors que l'UI n'en a besoin qu'à l'ouverture du document, prévoir un mode résumé/additif (`view=summary`, `include_content=false` ou schéma Summary dédié).

Cette optimisation peut être livrée dans le même CCR ou dans un CCR séparé ; la Contract Release doit rester explicite sur la présence ou non du contenu lourd dans les réponses de liste.

## 9. UX expectations

Une fois le contrat publié, le frontend pourra :

1. charger la première page du transcript pour rendre immédiatement la session ;
2. charger les pages suivantes à la demande / au scroll ;
3. ne charger les historiques secondaires qu'à l'ouverture de leur panneau ;
4. repartir du début après une invalidation SSE qui rend le curseur local obsolète ;
5. ne jamais dépendre d'un `total` exact pour afficher le transcript.

Ce CCR ne demande **aucune modification UI** dans la même release backend.

## 10. Performance / volume assumptions

Le contrat doit être vérifié avec des jeux synthétiques suffisamment grands pour révéler les comportements O(n) sur le premier écran, par exemple :

- session courte : ~100 segments ;
- session moyenne : ~5 000 segments ;
- session longue : ~50 000 segments ;
- historiques : plusieurs milliers d'entrées lorsque le modèle le permet.

Critères de performance recommandés, indépendants du matériel :

- la taille de la réponse d'une page croît avec `limit`, pas avec la taille totale de la collection ;
- pour `view=segments`, la mémoire/résultat intermédiaire du premier page-load ne doit pas nécessiter de matérialiser les N segments complets ;
- pour `view=utterances`, le travail peut dépasser légèrement `limit` pour la consolidation/look-ahead, mais ne doit pas reconstruire l'ensemble du transcript avant de rendre la première page ;
- le benchmark API de CCR-040 doit ajouter au minimum un scénario transcript complet vs première page sur session longue ;
- publier p50/p95/p99 et `response_bytes` pour ces scénarios.

Aucun seuil absolu en millisecondes n'est imposé par ce CCR : CCR-040 fournit déjà le mécanisme permettant de mesurer sur le matériel cible.

## 11. Acceptance criteria

- [ ] `GET /sessions/{id}/transcript` supporte une pagination additive.
- [ ] Le transcript cursor-based possède un ordre déterministe documenté.
- [ ] `view=utterances` ne change pas sa sémantique aux frontières de pages.
- [ ] Une première page de transcript n'exige pas la matérialisation complète du transcript.
- [ ] `CursorPage` n'impose pas de calcul de `total`.
- [ ] Les endpoints déjà `limit+offset+Page` restent compatibles.
- [ ] Les historiques `limit`-only retenus par le backend gagnent une continuation réelle (`offset/page` ou justification documentée).
- [ ] Les collections non paginées retenues ont une cardinalité bornée ou une justification explicite.
- [ ] Les réponses de liste lourdes sont examinées pour éviter le chargement de contenu inutile.
- [ ] Le benchmark CCR-040 inclut un cas de session longue paginée.
- [ ] La Contract Release explique la compatibilité des anciens clients non paginés.

## 12. Compatibility

Objectif : **API MINOR additive**.

- ajout de paramètres optionnels ;
- ajout optionnel de `page` dans les réponses existantes ;
- comportement API 1.21 préservé pour les clients qui n'utilisent pas la pagination ;
- aucune suppression de champ ;
- aucune modification de l'ordre historique sans documentation.

Une limitation par défaut de réponses auparavant illimitées serait potentiellement cassante et ne doit pas être introduite silencieusement dans une API MINOR.

## 13. Open questions for backend

1. Pour le transcript, le curseur doit-il encoder une révision/snapshot ou seulement la dernière clé temporelle/source consommée ?
2. Quelle limite par défaut/maximale est acceptable (`200/500` proposés) ?
3. Le backend peut-il consolider `utterances` de façon incrémentale sans parcourir tous les segments précédents ?
4. Quels endpoints candidats de la section 6 sont réellement bornés dans l'implémentation et peuvent rester non paginés ?
5. Les listes documents/batch chargent-elles actuellement le Markdown complet depuis SQLite ?
6. Faut-il introduire un `SessionDocumentSummary` / `BatchTranscriptionSummary` ?
7. Pour `/search`, `offset` suffit-il ou un curseur basé sur score/rang FTS serait-il préférable à long terme ?

---

# Backend decision

Status: **resolved**

## Decision

CCR accepté. Le transcript utilise un curseur opaque basé sur la dernière clé `(started_at_ms,id)` consommée et lié à la session, à la vue et aux paramètres de consolidation. Aucun snapshot transactionnel long n’est imposé : après mutation/SSE, le client peut repartir sans curseur.

- Pagination transcript activée uniquement si `limit` ou `cursor` est fourni ; sans ces paramètres, le comportement API 1.21 complet est conservé.
- `limit` transcript : défaut 200 en mode paginé, maximum 500.
- `view=segments` lit au plus `limit+1` lignes utiles.
- `view=utterances` consolide incrémentalement avec look-ahead minimal et ne coupe jamais une utterance à une frontière de page.
- Les historiques candidats gagnent `offset + Page {limit,offset,total}`.
- Les collections auparavant non bornées (PJ, documents, segment-splits, batch-transcriptions) restent complètes pour les anciens clients et deviennent paginables lorsque `limit/offset` est fourni.
- La liste batch accepte `include_content=false` pour omettre le Markdown ; les routes détail restent l’autorité pour le contenu lourd.
- SQLite v21 est inchangé.

## Final contract

API **1.22.0**, additive. Nouveau schéma `CursorPage`. Paramètres `limit/cursor` sur le transcript et `offset/page` sur les historiques retenus.

## Contract version

1.22.0

## Released in backend

Ambient Transcriber **1.31.0** / SQLite **v21 unchanged**.
