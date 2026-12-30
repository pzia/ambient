---
name: ambient-tests
description: Concevoir, placer, exécuter ou réorganiser les tests Ambient en distinguant unitaires, intégration, API et navigateur.
---

# Tests Ambient

Utiliser ce skill lorsqu'une tâche ajoute des tests, corrige une régression, modifie la stratégie de validation ou déplace des tests.

## Choisir l'emplacement par responsabilité

- `tests/` : tests backend Python (pytest), tests API (FastAPI TestClient)
- `frontend/` : tests navigateur (Playwright), tests unitaires TypeScript
- `deploy/` : tests d'installation dans des racines XDG isolées

## Niveaux

- **Unitaire** : fonction/classe isolée, pas de service réel. Exemple : `tests/test_decorations.py`, `tests/test_vad.py`
- **Intégration** : plusieurs composants réels, serveur local. Exemple : `tests/test_product.py`, `tests/test_capture_api.py`
- **API** : endpoints REST via TestClient. Exemple : `tests/test_attachments_api.py`, `tests/test_mcp_clients.py`
- **Navigateur** : Playwright, parcours utilisateur complets. Exemple : `tests/browser.sh`, `frontend/editor.spec.ts`
- **Installation** : scripts shell dans XDG isolés. Exemple : `tests/install.sh`

## Contrats

- Tous les tests Python doivent être collectés par pytest, aucun silencieusement ignoré
- Tests déterministes sans réseau réel ni données utilisateur
- Fixtures synthétiques uniquement, jamais de transcripts ou audio réels
- Mocks réservés aux tests, étiquetés comme tels
- Rapporter les tests réussis, non exécutés et les blocages honnêtement
