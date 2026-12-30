# Contrat d'hébergement UI — backend 1.6.0

Ce document complète OpenAPI. Il décrit le service du build frontend statique en production locale.

## Origine par défaut

```text
http://127.0.0.1:8766
```

## Routage

```text
/                  UI (index.html)
/sessions/42       UI SPA -> index.html pour une navigation HTML
/speakers          UI SPA -> index.html pour une navigation HTML
/search            UI SPA -> index.html pour une navigation HTML
/assets/*          fichiers statiques du build

/api/v1/*          API métier, jamais capturée par le fallback SPA
/docs              Swagger, jamais capturé par le fallback SPA
/openapi.json       alias OpenAPI backend
```

Les routes API historiques non versionnées restent disponibles pour les clients non-HTML. Une navigation navigateur (`Accept: text/html`) peut utiliser les mêmes chemins comme routes SPA.

## Bundle UI attendu

```text
ambient-transcriber-ui-v0.1.0.zip
├── ambient-ui-manifest.json
├── index.html
└── assets/
    └── ...
```

Manifest :

```json
{
  "schema_version": 1,
  "name": "ambient-transcriber-ui",
  "ui_version": "0.1.0",
  "api": {
    "major": 1,
    "minimum": "1.0.0"
  },
  "entrypoint": "index.html"
}
```

## Installation

```bash
ambient-transcriber ui-install ambient-transcriber-ui-v0.1.0.zip
ambient-transcriber ui-status
```

Optionnellement :

```bash
ambient-transcriber ui-install ambient-transcriber-ui-v0.1.0.zip --sha256 '<sha256>'
```

L'installation :

1. valide le SHA-256 si fourni ;
2. refuse traversée de chemin et symlinks dans le ZIP ;
3. valide le manifest et la compatibilité API ;
4. installe sous `~/.local/share/ambient-transcriber/ui/releases/<version>/` ;
5. bascule atomiquement `ui/current` ;
6. ne nécessite pas de redémarrage du service API.

## URLs relatives obligatoires

Le code frontend doit utiliser :

```ts
fetch("/api/v1/sessions")
new EventSource("/api/v1/events")
```

et ne doit pas coder `127.0.0.1:8766` en dur.

## Cache

- `index.html` : `Cache-Control: no-cache` ;
- assets fingerprintés : cache long `immutable` ;
- autres fichiers : cache court.

## Sécurité

Par défaut le serveur reste lié à `127.0.0.1`. Une exposition LAN nécessite une décision explicite et une couche d'authentification adaptée.

## Cache API (depuis API 1.23)

Les règles ci-dessus concernent les assets statiques UI. Les réponses `/api/v1/*` ont leur propre politique publiée par OpenAPI (`x-ambient-cache-control`) et les headers HTTP effectifs. L’UI ne doit pas imposer globalement `cache: "no-store"` aux GET API.
