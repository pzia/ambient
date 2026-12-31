# ADR-0142 : Migrations additives SQLite de l'alpha

Statut : correctif réversible pour #142. Cette décision ne valide ni une migration
destructive ni une évolution de `user_version`.

## 1. Contexte

Les tables `job_versions`, `speaker_profiles` et `speaker_assignments` ont été
ajoutées sans changer `user_version=1`. La table `workers` (#122) était ensuite
créée paresseusement hors de `store.py` : elle existait sur les installations
actives mais pas dans la base neuve de référence. L'updater comparait la base
live à cette base neuve et refusait toute différence. Une installation existante
ne pouvait donc plus déployer `main`, et le nouvel updater ne pouvait pas être
activé par l'ancien puisque le refus précède la bascule.

## 2. Décision

L'updater automatise uniquement les ajouts de tables ordinaires et d'index :

- tout objet live doit exister dans la source avec un SQL strictement identique ;
- le DDL de `workers` est centralisé dans `store.py` et réutilisé par
  `workers.py`, sans exception permissive dans la comparaison ;
- les vues, triggers, tables virtuelles, modifications et suppressions sont refusés ;
- un snapshot SQLite cohérent précède l'écriture ;
- les DDL sont exécutés dans `begin immediate`, puis le schéma et `integrity_check`
  sont vérifiés avant `commit` ;
- toute erreur annule la transaction.

Les ajouts sont rétrocompatibles : lors d'un rollback du code, l'ancienne version
ignore les nouvelles tables et les nouveaux index. Ils sont donc conservés plutôt
que restaurés destructivement. La sauvegarde technique reste disponible pour un
diagnostic ou une restauration manuelle.

## 3. Bootstrap des installations déjà bloquées

Le correctif ne peut pas être activé par l'ancien updater tant que les tables
additives manquent. `deploy/bootstrap_schema_2026_12_31.py` fournit une migration
one-shot limitée à `job_versions`, `speaker_profiles`, `speaker_assignments` et
`workers`, avec le schéma de référence embarqué dans le script. Il accepte une
table `workers` déjà créée par l'ancienne version uniquement si son SQL est
strictement identique à la référence.

Le dry-run est le défaut. `--apply` exige des services arrêtés, crée une
sauvegarde SQLite neuve et refuse tout écart inattendu. Après succès, le même SHA
de fusion peut être déployé par l'ancien updater. Ce script ne doit pas être
réutilisé pour une autre révision de schéma.

## 4. Limites et suite

Cette ADR ne met pas en place les migrations versionnées exigées à terme par la
spécification. Un changement de `user_version`, une modification de table ou une
suppression nécessitera un framework explicite avec migration avant/arrière et
procédure de bootstrap adaptée.

Les tests utilisent uniquement des bases factices. Ils couvrent le schéma réel de
`store.py`, les ajouts, l'idempotence, la conservation des données, le rollback de
transaction et les refus. La validation sur une installation réelle reste à
effectuer par le mainteneur après revue et CI verte.
