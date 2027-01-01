# ADR-0039 — Compaction de l'historique des opérations : analyse de sûreté et phase 1

Statut : phase 1 livrée (inventaire, simulation, snapshot vérifié, intégrité, mesures). **Aucune suppression implémentée** : la phase 2 (application) exige la preuve d'équivalence décrite ci-dessous. Ticket #39, contrainte « sans auto-merge » respectée (PR brouillon).

## 1. Pourquoi les ops sont porteur de sémantique (analyse de rejeu)

L'historique `ops` n'est pas un journal passif. Quatre consommateurs en dépendent :

1. **Idempotence** : `core.reconcile` retrouve l'ancre d'un asset par `oid = "audio:<aid>"` et `core.change` par `oid` quelconque. Supprimer une op, c'est casser la déduplication des retries : une finale rejouée réinsérerait une ancre en double.
2. **Ancres audio** : `core.anchors` rejoue toutes les ops dans l'ordre des `rev` pour calculer les plages de chaque asset. Toute suppression modifie la chaîne de transformations (deltas de positions), donc les ancres — sauf preuve d'équivalence.
3. **Chaînes de rebase** : `core.rebase_edit` rejoute les ops postérieures à `base` pour repositionner une édition ; seuls les origins `append`/`chronological`/`upgrade` y sont acceptains, les autres provoquent `Conflict`. Supprimer une op change les positions calculées pour les éditions futures.
4. **Traces de rebase** : `runtime["edit-request:<oid>"]` conserve la requête originale quand `change` a ajusté position/base ; ces clés référencent des `oid` précis.

Le corps du document (`sessions.body`) est dénormalisé et n'est jamais reconstruit depuis `ops` : la compaction ne doit donc **jamais** y toucher, et toute suppression doit laisser `anchors()` et les chaînes de rebase strictement identiques.

## 2. Conséquences pour la compaction

- Les ops de base (`oid = "audio:<aid>"`, origins `append`/`chronological`) sont **intouchables** tant que l'asset peut recevoir des upgrades : elles portent l'idempotence et créent les ancres.
- Une chaîne d'`upgrade` ne peut être fusionnée que si le rejeu produit des ancres et des positions **strictement identiques** ; les chevauchements ambigus (`anchors` les approxime déjà) interdisent toute fusion automatique dans ces zones.
- Les corrections humaines (`origin = "human"`) et les choix de version (`version_choice`) sont **conservés intégralement**, ainsi que les versions brutes (`job_versions`) et la politique de rétention des transcriptions (contrainte #39).
- Toute application future devra être **transactionnelle, reprenable après interruption**, précédée d'un **snapshot vérifié** et suivie d'une **vérification par rejeu** (ancres avant/après identiques, corps inchangé, oids préservés), avec retour arrière automatique sur divergence.

## 3. Phase 1 livrée (commande `ambient compact`)

- `ambient compact [sid] [--json]` : contrôle d'intégrité SQLite obligatoire (`quick_check`, abandon sinon), inventaire par session et par origin (ops, octets de payload, assets, versions brutes conservées), analyse des chaînes d'upgrades par ancre avec **verdicts explicites** (`candidate` / `blocked` + bloqueurs : ops intercalées, traces `edit-request`, origins hors chaîne, ancres chevauchantes dans la région du corps), mesures (ops, octets, économie projetée, temps).
- `ambient compact [sid] --apply` : crée le **snapshot vérifié** (backup SQLite + `quick_check` + comparaison des compteurs de tables) puis **refuse** toute suppression en attendant la preuve d'équivalence — code de sortie 2, snapshot conservé sous `backups/compact/`.
- **Aucune mutation des ops dans les deux modes** (garantie testée).

## 4. Phase 2 (hors périmètre de cette PR)

Implémenter l'application uniquement pour les chaînes `candidate`, avec vérification par rejeu avant commit et retour arrière sur divergence ; documenter les mesures avant/après réelles et la réversibilité. Tant que cette preuve n'existe pas, `--apply` reste refusé.
