# CCR-036 — Sélection du STT via CLI et API

Status: **resolved**  
API target: **v1.19.0**  
Backend target: **v1.28.0**  
SQLite: **v19 unchanged**

## Problem

Le backend savait déjà exécuter plusieurs backends et profils STT, mais le choix actif restait une modification manuelle de `config.toml`. Le projet UI ne disposait donc pas d'un contrat permettant d'énumérer les profils sélectionnables ni de changer indépendamment le STT live et le STT batch.

## Decision

Le registre `[speech.models.*]` devient la source des profils nommés, complétée par les backends configurés historiquement. Chaque profil exposé possède un identifiant logique, un libellé UI, son backend/modèle, son état de configuration/disponibilité et ses scopes `live` / `batch`.

### CLI

```bash
ambient-transcriber stt-list
ambient-transcriber stt-status
ambient-transcriber stt-set --scope live whisper-turbo
ambient-transcriber stt-set --scope batch whisper-small
```

`stt-set` modifie uniquement le scope demandé et persiste la sélection dans le fichier TOML chargé. Il n'écrit jamais un chemin fourni arbitrairement par l'UI : l'appelant choisit un `model_id` déjà découvert.

### API

```http
GET   /api/v1/stt
GET   /api/v1/stt/models
PATCH /api/v1/stt
```

Exemple :

```json
{"scope":"batch","model_id":"whisper-small"}
```

Le PATCH est refusé avant toute écriture si l'identifiant est inconnu ou si le profil n'est pas sélectionnable sur cette installation.

### Persistance et restart

La réécriture TOML est ciblée et atomique. Le processus API met à jour sa propre vue en mémoire, mais le daemon possède son backend STT déjà instancié : un restart des services reste requis pour garantir l'application partout. La réponse expose `restart_required` et `restart_components`.

`GET /api/v1/stt` peut détecter un restart encore nécessaire en comparant la sélection persistée avec le snapshot runtime du daemon.

### Compatibilité des aliases Whisper

Un profil `speech.models.whisper-small` pointant vers `/.../whisper/small` est reconnu comme actif si une ancienne configuration batch utilise encore l'alias `small`.

## Non-goals

- installation/téléchargement automatique d'un modèle depuis l'UI ;
- acceptation d'un chemin de modèle libre dans le PATCH ;
- remplacement automatique du STT live lorsqu'on change le STT batch, ou inversement.
