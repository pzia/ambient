# ADR-0108 — Timeline de conversation et réconciliation multi-sources

Statut : prototype vertical #108, réversible. Les fixtures sont synthétiques ; aucune qualité STT, latence native ou validation matérielle n’est déduite de ce prototype.

## 1. Décision

Une conversation possède une timeline de référence en échantillons à `SAMPLE_RATE`. Les `AudioReference` v2 restent l’autorité des chunks bruts. Une `TimeMap` projette chaque domaine d’horloge source vers cette timeline ; elle ne duplique ni les ranges échantillons ni les PCM.

L’état #108 est persisté dans `runtime` sous `reconciliation:<sid>:v1`, avec `reconciliation:current` pour la conversation live unique. Ce choix préserve `user_version=1` et l’identité de `sqlite_master`, contraintes de l’updater. Les lectures-modifications-écritures utilisent la transaction SQLite existante. Une évolution du modèle JSON portera un nouveau suffixe de version et une migration explicite, sans réécriture silencieuse.

`GET /api/v1/sessions/{sid}/reconciliation` expose l’état typé au token principal. Le token reader/MCP n’y a pas accès par défaut. Aucun endpoint de ce prototype ne contacte un provider ou ne modifie le document édité.

## 2. Entités et provenance

| Entité | Identité et contenu | Relations et invariant |
|---|---|---|
| `TimeMap` | source, `clock_domain`, offset, dérive ppm, confiance, provenance | Projette une `AudioReference` vers la timeline ; un domaine de reprise distinct reçoit une map distincte. |
| `RecognitionRun` | moteur audio ou LLM audio, modèle/version, capacités déclarées, assets d’entrée, intervalle, segmentation entrée/frais, hash, séquence | Conserve recouvrements et segmentations propres. Ne modifie jamais l’audio brut. |
| `TranscriptHypothesis` | texte, mots et temps seulement si déclarés, confiance seulement si déclarée, intervalle, statut, run parent | Plusieurs hypothèses restent consultables, y compris après escalade ou consolidation. |
| `ConsolidationRun` | LLM de texte, modèle/version, prompt, hash du snapshot, hypothèses d’entrée | Distinct d’un `RecognitionRun` ; ne crée aucune preuve acoustique. |
| `ConsolidationProposal` | opérations texte, hashes avant/après, modèle/prompt, confiance, incertitudes, revue | Diff réversible limité au texte des spans ; aucun champ temps, source ou locuteur. |
| `EscalationRequest` | intervalle, motif, contexte borné, moteur/modèle, hash, clé idempotente, cooldown, budget, profondeur, consentement | Déclenche au plus un nouveau run borné ; ne remplace pas les runs initiaux. |
| `CanonicalSpan` | intervalle, texte, statut proposé/validé/contesté/corrigé, hypothèse et proposition sources | La correction humaine prime. Un désaccord reste contesté et les passages ambigus restent séparés. |
| `RecoveryMarker` | moteur, intervalle, confiance consensuelle, hypothèses, séquence | Sert l’hystérésis après cooldown ; ne valide pas automatiquement un span. |

Les identifiants sont stables dans la conversation et les séquences persistent l’ordre logique. Les timestamps Unix restent des ancres de présentation ou d’initialisation, pas l’autorité d’ordonnancement lorsqu’une range et une TimeMap sont disponibles.

## 3. Mapping temporel et session

Pour un échantillon source `s` à la fréquence `r` :

```text
scaled = s * SAMPLE_RATE / r
reference_sample = offset_samples + round(scaled * (1 + drift_ppm / 1 000 000))
```

La première range d’un domaine est ancrée prudemment avec une confiance `0.5`. Une ancre Unix n’est utilisée que si elle est cohérente avec la timeline existante ; sinon la range est ancrée à sa fin courante avec la provenance `initial-range-anchor`. La dérive est bornée à ±100000 ppm. `calibrate_time_map()` exige une provenance de mesure explicite avant de modifier offset, dérive ou confiance.

Lors de l’enregistrement du spool, la range mappée est associée à l’asset. Pour la conversation live unique, la continuité est calculée entre les ranges mappées. Un trou supérieur à `300 * SAMPLE_RATE` ouvre une autre conversation même si le wall-clock semble proche ; à l’inverse, une valeur Unix incohérente ne déplace pas une range continue. Sans range v2 ou sans TimeMap, l’ancien repli `live.conversation()` reste utilisé. `sessions.active` demeure un champ Unix de compatibilité et de présentation.

Seuils du prototype :

- `CONFIDENCE_THRESHOLD = 0.8` : requis pour fusionner ou escalader ;
- `ESCALATION_CONFIDENCE = 0.55` : signal faible Tiny+Nano ;
- `ESCALATION_RECOVERY_CONFIDENCE = 0.7` : récupération consensuelle requise pour l’hystérésis ;
- recouvrement temporel minimal `0.8` pour dédupliquer, en plus du texte normalisé identique.

La similarité textuelle seule ne déduplique jamais. Sous le seuil temporel, les hypothèses restent séparées et contestées.

## 4. Routage et traitements asynchrones

| Niveau | Politique du prototype |
|---|---|
| Socle | Tiny alimente le live ; Nano produit une hypothèse finale distincte. Les deux sont conservées. |
| Escalade opportuniste | Un désaccord ou une confiance faible Tiny+Nano peut créer une `EscalationRequest` LLM audio sur l’intervalle précis, avec au plus huit hypothèses de contexte. |
| Batch audio ciblé | Turbo accepte uniquement un intervalle explicite, des assets bruts retenus qui le recouvrent et une session épinglée. Le run résultat doit rester dans cet intervalle et réutiliser les mêmes assets. |
| Consolidation texte globale | Un `ConsolidationRun` hashé par snapshot de toutes les hypothèses produit une proposition réversible. Les spans corrigés humainement sont exclus. |

Une escalade automatique exige une confiance TimeMap suffisante. La même clé d’idempotence retourne la même demande. Le cooldown est de 60 s. Après ce délai, un désaccord persistant reste sans nouvel appel : une `RecoveryMarker` consensuelle postérieure est requise, puis un nouveau signal faible. Budget, profondeur maximale et parenté acyclique bornent la chaîne. Un appel distant exige un consentement explicite ; aucun basculement distant automatique n’existe.

`complete_escalation()` est idempotent, limite le run résultat à l’intervalle demandé et exige un sous-ensemble des assets bruts de la demande. Il conserve les hypothèses initiales et ne promeut aucun `CanonicalSpan` automatiquement. Le run et l’hypothèse doivent porter la même confiance et la même provenance TimeMap ; un retry avec un contenu différent est refusé.

## 5. Réconciliation et révision humaine

`canonicalize()` traite les hypothèses dans l’ordre temporel et de séquence :

- range et texte compatibles au-dessus des seuils : un span proposé peut regrouper les références sans supprimer les hypothèses ;
- confiance insuffisante, recouvrement ambiguous ou textes discordants : spans séparés contestés ;
- span validé ou corrigé avec le même texte : pas de doublon automatique ;
- correction humaine différente : elle demeure intacte et toute proposition machine reste distincte.

`create_consolidation()` calcule les hashes avant/après et ne modifie ni les spans ni `sessions.body`. `review_proposal()` exige un reviewer humain. `render_proposal()` ne produit le texte qu’après acceptation et vérification des hashes courants ; `revert=True` réapplique les opérations inverses après vérification des hashes après. Les positions sont des points de code Unicode ; les opérations chevauchantes, ambiguës au même offset ou hors du document sont refusées.

## 6. Frontière temps réel et métriques

| Classe | Travaux | Métriques |
|---|---|---|
| Capture | continuité PCM, VAD, spool | frames lues/perdues, redémarrages de tracks, erreurs d’écriture, âge pending |
| Live | preview Tiny interactive | `first_partial` p50/p95 |
| Batch | Tiny final durable, Nano, Turbo, escalades, consolidation | `tiny_final` p50/p95, durée de job, RSS/CPU |

Nano, Turbo, TimeMap, escalades et consolidations n’ont pas de deadline live. Seules la capture et la preview Tiny ont une contrainte interactive. Les mesures de latence existantes restent dans `latency.py` ; #108 ne leur attribue pas de résultats non mesurés.

## 7. Migration et compatibilité

- Les sessions, assets, jobs et `AudioReference` existants restent inchangés.
- Les références legacy sans range v2 ne créent pas de timeline parallèle et conservent le repli existant.
- Les nouvelles données #108 sont additives dans `runtime` ; `store.init()` ne change ni `user_version` ni `sqlite_master`.
- La rétention des batchs différés est volontairement conservative : pin requis tant qu’un lease de rétention plus fin n’est pas intégré avec #103.
- Le corps édité et la réconciliation historique de `core.reconcile()` ne sont pas remplacés par ce prototype. Une future promotion de `CanonicalSpan` devra réutiliser les opérations d’édition et la priorité humaine de #113.

## 8. Preuves et limites

`tests/test_reconciliation.py` couvre mapping/dérive/reprise, calibration, continuité par échantillons, capacités déclarées, hypothèses Tiny+Nano+LLM audio, echo et ambiguïtés, correction humaine, escalade idempotente, consentement, budget, cooldown, hystérésis, batch ciblé avec assets immuables, consolidation réversible, revue humaine, timers, persistance et contrat REST.

Sont simulés : moteurs, LLM audio, LLM texte et mesures de confiance. Ne sont pas exécutés : inférence native réelle, appel provider, calibration sur le poste Ubuntu 26.04, mesures RSS/CPU/p95, campagne audio multi-sources réelle et validation des seuils sur matériel. Ces validations restent rattachées à #89 et #92. Le prototype ne déclare ni qualité de consolidation ni seuil de confiance validé en production.
