# Hotfix 1.35.1 — chaîne de capture et résolution Vosk

Backend : **1.35.1**  
API : **1.26.0 inchangée**  
SQLite : **v23 inchangé**

## Capture

La 1.35.0 a introduit une régression dans `daemon_capture.py` : `ManagedCapture` possédait des annotations de champs mais n'était plus décorée avec `@dataclass`.

Conséquence au runtime :

```text
capture_streams = {}
stream_opens = 0
last_error = "découverte streams: ManagedCapture() takes no arguments"
```

La 1.35.1 restaure `@dataclass` et ajoute un test de régression qui traverse `CaptureManager._start()`, enregistre une source, construit `ManagedCapture`, démarre le worker et vérifie l'incrément de `stream_opens`.

## Vosk

Le backend `local_vosk` ne doit pas hériter de `speech.model` lorsque le backend live sélectionné est par exemple `local_whisper`.

La 1.35.1 utilise dans ce cas `speech.local_vosk.model_path`. Lorsque `local_vosk` est réellement sélectionné, `speech.model` conserve sa priorité afin de respecter la sélection runtime existante.

## UI

Aucun changement de contrat. L'UI reste sur **API 1.26.0**.
