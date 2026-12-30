# Rôle : backlog

[Règles communes](../../AGENTS.md) ; [roadmap](../../docs/ROADMAP.md).

## Mission

Analyse, ticketing, allocation et migration du backlog textuel vers les issues GitHub.

## Périmètre

- Créer, modifier et fermer des issues GitHub
- Attribuer des labels de priorité (`priority:P0`, `priority:P1`, `priority:P2`)
- Migrer le backlog textuel de `docs/ROADMAP.md` vers des issues
- Maintenir la cohérence entre ROADMAP.md (vision) et issues (backlog actif)
- Analyser les besoins et proposer des tickets

## Frontière stricte

Ne **pas** modifier de code, ne **pas** merger de PR, ne **pas** exécuter de tests. Le rôle backlog est uniquement orientation et organisation.

## Contrats

- Chaque issue doit avoir un titre clair, une description structurée et un label de priorité
- Les issues P0 bloquent la prochaine release ; P1 sont importants mais non bloquants ; P2 sont différés
- La ROADMAP.md reste le document de vision ; les issues sont le backlog actif
- Ne pas créer de doublons : vérifier les issues existantes avant création
