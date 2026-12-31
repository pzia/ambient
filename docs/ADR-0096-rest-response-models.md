# ADR-0096 — Typage des réponses REST existantes sans rupture runtime

Statut : accepté pour #96, réversible. Les réponses HTTP et les comportements métier restent inchangés ; seuls leurs schémas et les validations de contrat sont précisés.

## 1. Contexte

Les anciens endpoints renvoyaient souvent `dict` ou `list[dict]`. OpenAPI décrivait donc un objet générique `additionalProperties: true`, parfois seulement un schema vide. Le comparateur interprétait l’ajout de propriétés requises comme une rupture, ce qui empêchait de documenter fidèlement des réponses déjà stables. Deux flux étaient en outre documentés comme `application/json` avec un schema vide alors que le runtime renvoie `audio/wav` ou `text/event-stream`.

## 2. Décision

Les réponses sont décrites par des modèles Pydantic dans `ambient/api_models.py` et par les annotations FastAPI existantes. Les champs connus sont requis lorsqu’ils sont toujours publiés, nullable lorsqu’ils sont publiés avec `null`, et typés par des littéraux lorsque les valeurs sont bornées. Les extras sont autorisés afin de préserver les champs ajoutés par le core sans les effacer lors de la validation.

Les formes SQLite sont conservées : `pin` et `purged` restent des entiers `0` ou `1`, pas des booléens. Les alias de profils comme `2b` restent identiques sur le fil. Les unions de conflits de locuteurs utilisent leur discriminateur `type`. Les réponses binaires et SSE déclarent leur véritable MIME.

Le comparateur accepte deux corrections étroites :

- le premier passage d’un objet de réponse totalement générique, sans propriétés et avec `additionalProperties: true`, vers un objet typé ou une union d’objets typés ;
- le remplacement d’un `application/json` de succès dont le schema est exactement vide par un flux `audio/*` ou `text/event-stream`.

Aucune exception ne s’applique aux requêtes, aux schémas déjà typés, à la suppression de propriétés, au changement vers un scalaire ou à la suppression d’un vrai contenu JSON documenté. L’ajout d’une propriété requise dans un schéma de réponse déjà typé reste une rupture signalée.

## 3. Vérifications

`tests/test_api_response_models.py` vérifie que chaque réponse 200 possède un contenu non générique, que les MIME audio/SSE sont exacts et que les réponses transcript, liste, doctor, comparaison moteur et événements conservent les structures produites par le core. `tests/test_contract_compare.py` couvre les refinements génériques, les unions, les corrections de flux et les ruptures qui doivent continuer à échouer.

Le contrat OpenAPI et le client TypeScript sont régénérés par `deploy/contract.sh`, puis comparés à `origin/main` par `deploy/compare_contract.py`.

## 4. Conséquences et limites

Les clients reçoivent des types plus précis sans changement intentionnel du runtime. Les champs extras restent compatibles mais ne sont pas documentés tant qu’un modèle ne les déclare pas. Les tests comparent les formes JSON, pas les performances ni les contenus privés. Aucune validation matérielle Ubuntu 26.04 ou campagne provider réelle n’est déduite de ce chantier ; elles restent dans #89.
