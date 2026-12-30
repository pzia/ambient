# Index d'autorité — Ambient

Distinction entre **spécification**, **implémentation** et **historique**.

## Spécification (autorité fonctionnelle)

| Document | Rôle |
| --- | --- |
| `docs/SPECIFICATION.md` | Exigences produit, décisions utilisateur, périmètre |
| `docs/EDITOR.md` | Contrat central de l'éditeur textuel |
| `docs/GNOME_APPLET.md` | Spécification fonctionnelle de l'applet GNOME |
| `docs/ARCHITECTURE.md` | Architecture technique cible |
| `docs/ROADMAP.md` | Feuille de route, priorités P0/P1/P2, gates de validation |

## Implémentation (état livré)

| Chemin | Description |
| --- | --- |
| `ambient/` | Backend Python/FastAPI |
| `frontend/` | UI Vue 3/TypeScript |
| `contracts/openapi.json` | Contrat OpenAPI généré |
| `deploy/` | Scripts de déploiement |
| `tests/` | Tests automatisés |

## Historique (mémoire figée)

| Chemin | Description |
| --- | --- |
| `legacy/` | Sources et tests du backend 1.38.0 / UI 0.38.0 — **hors build, hors dépendance** |
| `docs/LESSONS_LEGACY.md` | Enseignements du projet historique, scénarios R01–R10 |

## Règles d'autorité

1. **La spécification prime** sur l'implémentation : si le code contredit la spec, c'est le code qui est wrong
2. **L'implémentation prouve** : le code existant montre ce qui est réellement livré, pas ce qui est prévu
3. **L'historique informe** : `legacy/` est une mémoire, pas une dépendance ; les versions historiques ne sont pas la nouvelle application
4. **Les ADR documentent** les choix techniques réversibles : `docs/ADR-*.md`
5. **Les issues GitHub** sont le backlog actif ; la ROADMAP.md est la vision
