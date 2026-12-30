# Politique de livraison des agents — Ambient

## Preuves attendues

Avant de merger une PR, l'agent doit fournir :

- **Tests exécutés** : commandes exactes et résultats (ruff, mypy, pytest, frontend lint/build)
- **Contrat** : si l'API a changé, confirmation que `deploy/contract.sh` a été exécuté et que `compare_contract.py` ne détecte pas de rupture
- **Installation** : si `deploy/` a changé, confirmation que `tests/install.sh` passe
- **Limites** : tests non exécutés, blocages, validations matérielles restantes

## Clôture

- Une PR est mergée uniquement après revue et tests verts
- Les issues sont fermées avec un commentaire référençant la PR de merge
- Pas de merge automatique : validation humaine requise
- Pas de release stable sans validation sur le poste réel

## CI/CD

- La CI exécute : ruff, mypy, pytest, frontend lint/build, contrat, install, package
- Les checks CI doivent être verts avant merge
- Pas de dispatch/rerun redondant ; tests locaux ciblés d'abord

## Merge

- Seuls les rôles `cicd` et `focus` peuvent merger
- Merge via PR avec `--merge` (merge commit, pas squash)
- Pas de suppression de branche après merge (garder l'historique)
- Pas de tag ou release sans ordre explicite du mainteneur
