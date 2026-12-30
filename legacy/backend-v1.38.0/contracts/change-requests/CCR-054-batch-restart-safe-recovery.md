# CCR-054 — Reprise batch sûre après arrêt / redémarrage

Status: **resolved**  
Requested by: **User**  
Created: **2026-09-08**  
API target: **v1.24.0 (proposed)**  
Backend target: **v1.33.0 (proposed)**  
Breaking requested: **no**  
Priority: **P0**

## 1. Symptôme observé

Après un arrêt puis un redémarrage d’Ambient Transcriber, il semble que des traitements batch qui étaient déjà `running` soient remis dans la queue comme de nouveaux travaux.

Risque associé :
- double traitement STT ;
- création de versions batch en doublon ;
- consommation CPU / quota fournisseur inutile ;
- état UI ambigu ;
- historique batch bruité ;
- comportement non déterministe après restart.

Ce CCR doit d’abord confirmer le scénario exact par test reproductible, puis corriger la sémantique de reprise.

## 2. Règle de gestion attendue

Un restart ne doit **jamais créer un nouveau traitement logique** pour un batch qui était déjà en cours avant l’arrêt.

Après reprise, un job batch interrompu doit suivre une seule des stratégies contractées suivantes :

1. **reprendre le même job** / la même transcription batch ;
2. ou marquer le job comme `interrupted` puis **réessayer le même travail logique**, sans créer une nouvelle version batch utilisateur.

Dans tous les cas :
- un seul job actif doit exister pour la même clé logique ;
- aucun nouvel auto-enqueue ne doit dupliquer un job `pending`, `running` ou récupérable après crash ;
- le `force` utilisateur reste la seule manière explicite de créer une nouvelle version lorsque l’idempotence l’interdit normalement.

## 3. Startup recovery

Au démarrage du daemon, ajouter une phase explicite de réconciliation des jobs batch.

Pour les jobs trouvés dans un état non terminal (`running`, `cancelling`, ou équivalent) dont le worker précédent n’existe plus :

- déterminer qu’ils sont orphelins ;
- conserver leur identité logique ;
- les remettre dans un état récupérable déterministe (`pending` / `interrupted` / `retrying`) ;
- incrémenter éventuellement un compteur de tentative ;
- ne pas insérer une nouvelle ligne `batch_transcriptions` représentant une nouvelle version métier.

La récupération doit être idempotente : plusieurs restarts successifs ne doivent pas multiplier les jobs.

## 4. Auto-enqueue

`auto_enqueue_closed_sessions` doit exclure toute session possédant déjà :

- un batch `pending` ;
- un batch `running` ;
- un batch interrompu mais récupérable ;
- un batch `completed` lorsque CCR-043 s’applique.

Le changement de `config_hash`, le restart ou la disparition du PID worker ne doivent pas être interprétés comme une demande implicite de nouvelle version.

## 5. Identité / idempotence

Introduire ou formaliser une clé logique stable pour le travail batch, par exemple :

```text
session_id + source_hash + config_hash
```

avec une contrainte garantissant qu’une seule exécution active existe pour cette clé.

Si une nouvelle version est réellement demandée (`--force` / retraitement UI), elle doit recevoir une identité logique distincte explicitement générée par cette action.

## 6. Arrêt propre

Lors d’un arrêt contrôlé :

- ne pas ré-enfiler le job avant que le worker soit effectivement arrêté ;
- persister un état de transition explicite si nécessaire ;
- éviter qu’un shutdown et un startup simultanés puissent tous deux considérer le même travail comme disponible.

Le mécanisme peut utiliser lease, owner id, heartbeat ou autre stratégie interne. Le choix d’implémentation reste au backend.

## 7. Observabilité API / UI

Le statut d’un job récupéré après restart devrait permettre de distinguer :

```json
{
  "state": "pending",
  "recovered_after_restart": true,
  "attempt": 2
}
```

ou un équivalent contracté.

L’UI peut alors afficher temporairement :

> Reprise après redémarrage

sans présenter le travail comme un nouveau batch utilisateur.

## 8. Tests obligatoires

Ajouter au minimum les scénarios suivants :

1. démarrer un batch long ;
2. attendre l’état `running` ;
3. arrêter Ambient ;
4. redémarrer ;
5. vérifier qu’un seul travail logique existe ;
6. vérifier qu’aucune nouvelle version batch n’a été créée ;
7. laisser le traitement terminer ;
8. vérifier un seul résultat `completed`.

Cas supplémentaires :
- plusieurs restarts consécutifs pendant la reprise ;
- crash non propre du worker ;
- job `pending` au moment du restart ;
- coexistence avec auto-enqueue ;
- coexistence avec `run-now` (CCR-041) ;
- coexistence avec cancel (CCR-042) ;
- session déjà `completed` (CCR-043).

## 9. Acceptance criteria

- [ ] Un restart pendant un batch `running` ne crée aucun doublon logique.
- [ ] Un restart avec un batch `pending` ne crée aucun second job.
- [ ] Plusieurs restarts consécutifs restent idempotents.
- [ ] Le même résultat batch n’est pas publié deux fois.
- [ ] Aucun nouveau batch métier n’est créé sans action utilisateur explicite.
- [ ] L’auto-enqueue ignore les jobs actifs ou récupérables.
- [ ] La reprise après crash est observable.
- [ ] Le comportement est couvert par un test d’intégration stop/restart réel ou équivalent reproductible.


## Backend decision

Status: **resolved**

- La récupération ne s’exécute qu’après acquisition du verrou daemon exclusif.
- Un batch `running` orphelin repasse `pending` sur le **même `batch_id`** ; `recovery_count` est incrémenté et `recovered_at` enregistré.
- Un batch `cancelling` orphelin est finalisé `cancelled`.
- `auto_enqueue_closed_sessions` ignore toute session avec travail batch actif, indépendamment d’un changement de config/hash.
- `logical_key` formalise l’identité du travail ; `force=true` crée explicitement une nouvelle clé/version.
- SQLite v22 ajoute `logical_key`, `recovered_after_restart`, `recovery_count`, `recovered_at` et un index unique partiel sur la clé logique active.

## Final contract

API **1.24.0** ajoute les métadonnées de récupération à `BatchTranscription`.

## Released in backend

Ambient Transcriber **1.33.0 / SQLite v22**.
