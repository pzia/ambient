# CCR-061 — Frontière de session après interruption réelle

Statut : **Released** — backend 1.37.0.

## Besoin

Une suspension/hibernation du PC de plus de `session_idle_close_seconds` ne doit pas faire reprendre la même session au réveil.

## Décision

Le coordinateur mémorise l'heure murale de la dernière capture et compare l'écart réel avant toute reprise. Si l'écart atteint le seuil d'inactivité, la session courante est clôturée et la prochaine capture ouvre une nouvelle session. Le même mécanisme couvre silence prolongé, suspension et interruption temporaire du daemon.

## Compatibilité

La valeur existante `daemon.session_idle_close_seconds` reste utilisée ; aucun changement d'API ou de configuration obligatoire.
