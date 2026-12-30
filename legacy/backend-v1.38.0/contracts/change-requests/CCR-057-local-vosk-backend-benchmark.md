# CCR-057 — Backend STT local Vosk + intégration benchmark

Status: **resolved**  
Requested by: **User**  
Created: **2026-09-09**  
API target: **v1.26.0**  
Backend target: **v1.35.0**  
Breaking requested: **no**  
Priority: **P1**

## 1. Objectif

Ajouter Vosk comme backend STT local natif d’Ambient Transcriber afin de :

- l’utiliser comme moteur STT sélectionnable ;
- l’utiliser en batch ;
- l’exposer dans le catalogue des modèles STT ;
- le comparer avec les autres moteurs via le comparateur existant ;
- l’inclure dans les benchmarks de référence Ambient.

L’intégration doit rester additive et ne pas imposer Vosk aux installations qui ne l’utilisent pas.

## 2. Nouveau backend

Ajouter un backend :

```text
local_vosk
```

avec une configuration du type :

```toml
[speech.local_vosk]
model_path = "/path/to/vosk-model-fr"
word_timestamps = true
max_alternatives = 0

[speech.models.vosk-fr]
backend = "local_vosk"
model = "/path/to/vosk-model-fr"
language = "fr"
```

Le backend doit implémenter la même interface logique que les autres moteurs locaux :

```text
ready()
transcribe(...)
snapshot()
engine_name()
```

## 3. Dépendance optionnelle

Vosk doit être une dépendance optionnelle, par exemple :

```toml
[project.optional-dependencies]
stt-vosk = ["vosk>=..."]
```

Une installation Ambient sans Vosk doit continuer à fonctionner normalement.

## 4. Normalisation audio

Le backend Vosk doit accepter le format audio attendu par Ambient.

Le format privilégié est :

```text
PCM
mono
16 kHz
```

Si l’entrée n’est pas directement compatible, l’adapter Vosk doit normaliser vers un WAV temporaire compatible sans imposer cette contrainte à l’UI ou à la CLI.

## 5. Conversion du résultat Vosk

Les résultats Vosk doivent être convertis vers le format STT Ambient existant :

```json
{
  "text": "...",
  "segments": [
    {
      "id": 0,
      "start": 0.0,
      "end": 2.4,
      "text": "...",
      "speaker": null,
      "words": [
        {
          "start": 0.0,
          "end": 0.4,
          "word": "bonjour",
          "probability": 0.91
        }
      ]
    }
  ]
}
```

La diarisation native Vosk n’est pas requise pour cette première intégration.

## 6. Capacités publiées

Déclarer au minimum :

```text
timestamps            true
word_timestamps       true
diarization           false
language_detection    false
streaming             false
```

Le support streaming Vosk peut faire l’objet d’un CCR séparé.

## 7. Sélection STT

`local_vosk` doit être supporté par :

- le registre `[speech.models.*]` ;
- la sélection STT live lorsqu’elle utilise l’interface compatible ;
- la sélection batch ;
- les commandes/API de listing des modèles/backends ;
- les snapshots/capabilities.

## 8. Comparaison avec les autres moteurs

Le comparateur existant doit accepter Vosk comme cible :

```bash
ambient-transcriber stt-compare   ./sample.wav   --target vosk-fr   --target whisper-small   --target whisper-turbo   --target albert   --runs 3   --warmup
```

Avec une référence humaine :

```bash
ambient-transcriber stt-compare   ./sample.wav   --target vosk-fr   --target whisper-small   --target whisper-turbo   --target albert   --reference ./reference.txt   --runs 3   --warmup
```

Les métriques doivent rester comparables entre moteurs :

```text
WER
CER
latency_ms
RTF
word_count
char_count
```

## 9. Benchmark de référence

Le backend Vosk doit pouvoir être inclus dans le benchmark de référence Ambient utilisant les mêmes extraits que les autres moteurs.

Objectif :

- même audio ;
- mêmes références ;
- même protocole ;
- exécution séquentielle ;
- résultats comparables.

## 10. Batch

Le moteur doit pouvoir être utilisé comme STT batch :

```toml
[batch.stt]
backend = "local_vosk"
language = "fr"

[batch.stt.local_vosk]
model_path = "/path/to/vosk-model-fr"
```

L’intégration doit rester compatible avec :

- progression batch ;
- restart/recovery ;
- annulation ;
- `Run now`.

## 11. API / contrat

L’évolution doit rester additive.

Le catalogue STT doit pouvoir exposer :

```json
{
  "id": "vosk-fr",
  "backend": "local_vosk",
  "model": "/path/to/vosk-model-fr",
  "language": "fr"
}
```

Les contrats existants de comparaison et benchmark doivent être réutilisés autant que possible.

## 12. Tests obligatoires

Couvrir au minimum :

- backend absent / dépendance Vosk non installée ;
- modèle Vosk invalide ;
- transcription WAV 16 kHz mono ;
- normalisation d’un format audio non compatible ;
- timestamps mots ;
- comparaison Vosk vs Whisper ;
- calcul WER/CER avec référence ;
- utilisation batch ;
- reprise batch après restart ;
- catalogue CLI/API ;
- benchmark de référence.

## 13. Acceptance criteria

- [ ] `local_vosk` est un backend STT reconnu.
- [ ] Vosk reste une dépendance optionnelle.
- [ ] Un modèle Vosk peut être déclaré dans `[speech.models.*]`.
- [ ] Le backend produit le format STT Ambient existant.
- [ ] Les timestamps mots sont conservés.
- [ ] Le moteur fonctionne en batch.
- [ ] Il apparaît dans le comparateur STT.
- [ ] WER/CER/RTF/latence peuvent être comparés aux autres moteurs.
- [ ] Il peut être inclus dans le benchmark de référence.
- [ ] Aucun comportement existant n’est cassé.


---

# Backend decision

Status: **resolved**

Released in backend: **1.35.0**  
Contract version: **API 1.26.0**  
SQLite: **v23 unchanged**
