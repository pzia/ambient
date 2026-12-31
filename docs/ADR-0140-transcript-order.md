# ADR-0140 — Ordre canonique du transcript et métadonnées temporelles des partiels

Statut : correctif de placement pour #140, aligné avec #108 et #113. Reproduction automatisée sur le main `7f537db` avant correctif ; validation sur le poste cible reste dans #89.

## 1. Décision

L'ordre canonique ne dépend plus de la visibilité temporaire d'une ligne `assets`. Dès le premier appel de `reconcile()` pour un asset, son début audio est mémorisé dans `runtime` sous la clé `asset-start:<aid>`. La recherche du clip suivant lit ce mémo en complément de la table `assets` : un partiel de preview peut donc être placé correctement avant même l'enregistrement du clip, et la finale d'un clip plus ancien s'insère avant lui (`chronological`) au lieu d'être ajoutée en fin de document.

La priorité de lecture du début est : paramètre de l'appelant, ligne `assets`, puis mémo `runtime`. Le preview Live transmet son `start` (identique à celui du clip sauvegardé dans `audio.py`) ; la finale lit la ligne `assets`, déjà commitée quand le job est créé.

La branche `prior` (upgrade) ne déplace toujours aucun texte : elle remplace sur place l'ancre existante. Puisque chaque insertion de base est désormais chronologiquement correcte, les upgrades préservent l'ordre. Aucun réordonnancement automatique n'est introduit : déplacer un bloc pourrait déplacer silencieusement une correction humaine, ce que #140 interdit.

## 2. Partiel jetable, hypothèse finale, canon

Conformément à #108 et #113, les partiels Tiny restent jetables et non canoniques en cible architecturale. Étape intermédiaire conservée ici : ils restent dans le document pour l'édition immédiate (#113), avec un rebase entièrement couvert par les tests existants et ceux de #140. La distinction des rôles :

- **Partiel jetable** : `profile="partial"`, origine `append`/`chronological` puis `upgrade` ; jamais canonique, refusé après completion d'un job du même asset ;
- **Hypothèse finale** : profil final (`tiny`, `nano`, etc.) qui remplace le partiel sur son ancre par `upgrade`, selon la priorité `PROFILE_PRIORITY` (#104) ;
- **Canon** : le corps de session et ses opérations `ops`, ordonnés par `(start, aid)` dès la première ancre, indépendamment de l'ordre de completion.

Sortir complètement les partiels du document reste la cible de #108/#113 ; ce correctif ne la préjuge pas et ne change ni la segmentation ni le décodage.

## 3. Instrumentation

`TRANSCRIPT.RECONCILE` (composant `core`) est émis à chaque décision de placement : `sid`, `asset`, `profile`, `rev`, `origin` (`append`, `chronological`, `upgrade`, `proposal`), `pos`, clip suivant `following` et visibilité de sa ligne `assets` (`following_visible`). `ASSET.REGISTERED` (composant `spool`) est émis à l'insertion de la ligne `assets` avec `sid`, `asset`, `start` et l'existence préalable d'un partiel (`preview`). Aucun texte, audio, chemin privé ou secret : les clés sensibles restent expurgées par `observability` (#96). Ces événements sont corrélables dans le bundle borné de #135, qui reste à implémenter.

## 4. Réparation des sessions inversées

Aucune réécriture rétroactive n'est automatisée. Les sessions déjà inversées (ex. session 11 de #140) ne sont pas modifiées par ce correctif ; toute réparation doit être proposée sous forme de diff réversible avec validation humaine, en articulation avec #80.

## 5. Preuves et limites

`tests/test_transcript_order.py` : reproduction minimale qui échouait sur le main avant correctif (`B final\nA final` au lieu de `A final\nB final`), finale avant premier partiel, deux assets enregistrés dans les deux ordres de completion, trois assets hors ordre, édition humaine entre les appels (non déplacée), retry idempotent, conflit réel de plage (proposition conservée), repli historique quand le début est inconnu, et expurgation des événements. La suite complète passe (468 tests), ainsi que Ruff et mypy.

Preuve statique et reproduction automatisée uniquement : aucune validation sur le poste cible, aucune campagne sur des sessions réelles, aucune mesure de fréquence du défaut avant correctif. La promotion P0 suggérée par #140 sur reproduction doit être arbitrée par le responsable de produit ; la validation matérielle reste dans #89.
