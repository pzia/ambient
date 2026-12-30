# Hébergement UI de production

## Séparation conservée

```text
ambient-transcriber-ui          ambient-transcriber
         │ build                       │
         ▼                             │
       dist/                            │
         │ ZIP + manifest              │
         └──────── ui-install ─────────►│
                                        ▼
                              serveur HTTP :8766
                              ├── /api/v1/*
                              ├── /docs
                              └── /* -> UI statique
```

Le backend ne compile pas le frontend. Il sert uniquement les fichiers produits par un projet UI indépendant.

## Format du ZIP

```text
ambient-ui-manifest.json
index.html
assets/...
```

Exemple de manifest :

```json
{
  "schema_version": 1,
  "name": "ambient-transcriber-ui",
  "ui_version": "0.1.0",
  "api": {"major": 1, "minimum": "1.0.0"},
  "entrypoint": "index.html"
}
```

## Installer

```bash
ambient-transcriber ui-install ambient-transcriber-ui-v0.1.0.zip --sha256 '<sha256>'
ambient-transcriber ui-status
```

Destination :

```text
~/.local/share/ambient-transcriber/ui/
├── releases/<ui_version>/
└── current -> releases/<ui_version>
```

La bascule `current` est atomique. Le serveur résout `current` à chaque requête, donc le déploiement ne requiert pas de restart.

## Routage

- `/api/*`, `/docs`, `/openapi.json` restent backend ;
- fichier statique existant : servi directement ;
- navigation HTML inconnue : fallback `index.html` ;
- anciens aliases API non versionnés restent accessibles aux clients non-HTML.

Cela permet simultanément :

```text
GET /sessions/42 + Accept:text/html  -> SPA
GET /sessions/42 + Accept:*/*        -> ancien alias JSON de compatibilité
```

## Cache

- `index.html`: `no-cache` ;
- assets fingerprintés: `max-age=31536000, immutable` ;
- autres fichiers statiques: cache court.

## Sécurité du package

`ui-install` refuse :

- traversée `../` ;
- chemins absolus ;
- symlinks dans le ZIP ;
- manifest invalide ;
- UI nécessitant un API major différent ou une version API minimale supérieure au backend.

Le serveur reste en loopback par défaut (`127.0.0.1`).
