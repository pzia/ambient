# Frontend handoff — API 1.14.0

Source de vérité : `contracts/openapi.yaml`.

## 1. Sources de capture (CCR-025)

### Inventaire

`GET /api/v1/capture-sources`

Afficher pour chaque source : nom/device, direction, défaut PipeWire, préférence explicite (`true|false|null`) et `effective_enabled`.

### Mutation

`PATCH /api/v1/capture-sources/preferences`

```json
{
  "preferences": [
    {"key": "input:alsa_input...", "enabled": true},
    {"key": "input:bluez_input...", "enabled": false}
  ]
}
```

L'UI doit permettre d'éteindre explicitement les micros redondants (ex. PC + smartphone). Une préférence utilisateur prime sur la découverte automatique. Après mutation, recharger l'inventaire/état capture.

Pour un retraitement, `AudioReprocessRequest.source_keys` permet de ne sélectionner que les archives issues des sources voulues. Utiliser les `archives[].source_key` de l'état audio de session.

## 2. Routage STT hybride (CCR-026)

`GET /api/v1/stt/routing`

Afficher au minimum : `mode`, route active, raison, backlog et seuils. Le routage concerne uniquement les **nouveaux** jobs : ne jamais présenter un job déjà running comme migré.

En mode `hybrid`, le provider est un délestage de charge; la provenance réelle reste portée par `stt_engine`/les événements de transcription.

## 3. Stockage hot/cold (CCR-024)

La vue stockage peut distinguer :

- `hot_root` : DB/staging/travail rapide ;
- `archive_root` / `retained_audio_path` : gros volume historique ;
- `retained_audio_staging_path` ;
- `archive_on_close`.

Le passage staging -> archive est un déplacement après fermeture. En cas d'échec, le fichier chaud reste la source de vérité : ne jamais signaler une perte simplement parce que le chemin froid n'est pas encore disponible.

## 4. Benchmark multi-modèles (CCR-027)

Les requêtes de comparaison acceptent `warmup` et `repetitions`. Pour l'affichage vitesse, privilégier `latency_median_ms` et `rtf`. `ranking.speed` est utilisable sans référence humaine.

`ranking.quality_then_speed` n'est significatif que lorsqu'une référence humaine a été fournie (WER/CER). Sans référence, l'accord inter-modèles indique seulement le niveau de désaccord.

## Compatibilité

API 1.14.0 est additive par rapport à 1.13.0. Les clients stricts doivent être régénérés afin de récupérer les nouveaux schémas/attributs.
