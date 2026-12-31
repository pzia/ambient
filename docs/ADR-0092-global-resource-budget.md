# ADR-0092 — Budget global provisoire des processus moteurs

Statut : phase code réversible pour #92/#107. Cette politique de sécurité conservatrice n’est pas une calibration matérielle et ne clôt aucun des deux tickets.

## 1. Décision

Chaque spawn acquiert atomiquement une réservation avant de créer le processus. La réservation est attachée au `Popen`, puis libérée après sa terminaison ; les processus morts sont purgés du registre. Les réservations en cours de spawn comptent déjà, ce qui ferme la course entre preview, jobs one-shot et workers persistants.

Les réservations correspondent aux plafonds `prlimit --as` :

- Tiny one-shot et preview : 1 Gio, enveloppe Tiny déjà utilisée par le live ;
- autres jobs one-shot : 8 Gio ;
- workers persistants CrispASR et Parakeet : 8 Gio.

Le budget provisoire est `min(RAM totale, max(75 % de la RAM totale, 1 Gio))`. Il laisse une part au core, à la capture et au système tout en empêchant l’affamement de Tiny sur petite machine. Les pages partagées peuvent être comptées plusieurs fois dans le RSS agrégé : le diagnostic est conservateur, pas une mesure de mémoire physique unique.

## 2. Priorité Tiny et préemption

Si une réservation Tiny ne rentre plus, un drapeau de préemption est levé. Les nouveaux profils lourds sont refusés et `should_yield()` demande aux profils lourds actifs de se terminer. Après libération, une nouvelle tentative Tiny peut réserver et efface le drapeau. Un profil lourd n’est jamais favorisé contre Tiny.

La consultation `can_acquire()` est sans effet de bord : doctor ne déclenche aucune préemption. Le drapeau est effacé après une réservation Tiny réussie ou lorsque le registre ne contient plus aucun processus.

L’admission système existante (batterie, charge, inactivité) reste indépendante. `RESOURCE_BUDGET` signale dans doctor qu’aucun profil lourd supplémentaire ne peut être admis ou qu’une préemption est demandée.

## 3. Diagnostic et contrat

Doctor publie `resource_budget` : réservations, RSS agrégé, budget, nombre de processus, drapeau de préemption et dépassement. Ce champ est optionnel dans le schéma pour rester compatible avec les anciens serveurs ; le serveur courant le publie toujours. Aucun chemin, argument de processus, transcript ou secret n’est inclus.

## 4. Preuves et limites

`tests/test_resource_budget.py` couvre admission/release, préemption Tiny, processus mort, RSS, échec de spawn, refus avant claim, doctor et petites enveloppes. La fixture pytest isole le registre et donne 32 Gio par défaut aux anciens tests ; les scénarios de refus imposent leurs propres limites. Les tests Parakeet existants exercent toujours un vrai subprocess IPC avec faux runtime natif.

Ne sont pas validés : RSS/CPU réels des modèles, mémoire partagée native, annulation chronométrée, p95, absence d’OOM ou continuité audio sur Ubuntu 26.04. Le durcissement systemd, l’âge `jobs.created` et la calibration des seuils restent ouverts. Ces mesures et la validation matérielle restent dans #89 ; les critères natifs de #92/#107 ne sont pas déclarés satisfaits.
