# Rôle : frontend

[Règles communes](../../AGENTS.md) ; [éditeur](../../docs/EDITOR.md).

## Mission

UI Vue 3/TypeScript, CodeMirror 6, accessibilité, decorations de provenance, panneaux web.

## Périmètre

- Fichiers sous `frontend/` : `App.vue`, `decorations.ts`, `schema.ts`, `main.ts`, `editor.spec.ts`
- Composants Vue, extensions CodeMirror, styles CSS
- Accessibilité : ARIA, focus clavier, contrastes, annonces
- Decorations de provenance (ticket #15)
- Panneaux web : sessions, réglages, diagnostics, audio/versions

## Frontière stricte

Ne **pas** modifier le backend Python (`ambient/`), les scripts CI (`deploy/`), ou la documentation (`docs/`). Les changements backend passent par le rôle core.

## Contrats et preuves

- Build Vite et lint Prettier doivent passer
- Tests Playwright pour les parcours principaux si modifiés
- Accessibilité : labels ARIA, focus visible, contrastes AA clair/sombre
- Decorations CodeMirror : ne jamais modifier le texte du document, uniquement le style
- Préserver focus, curseur, sélection, scroll pendant les arrivées live
