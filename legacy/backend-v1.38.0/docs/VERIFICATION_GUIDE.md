# Recette Ambient Transcriber 1.7.0

## 1. Mise à jour

```bash
ambient-transcriber self-update ~/Téléchargements/ambient-transcriber-v1.7.0.zip --sha256 '<sha256>'
ambient-transcriber --version
ambient-transcriber status
```

Attendu : `ambient-transcriber 1.7.0` et service actif si celui-ci l'était avant la mise à jour.

## 2. PipeWire natif

```bash
ambient-transcriber streams
```

Le champ `native_pipewire` ne doit plus contenir `Extra data`. Les propres captures Ambient doivent rester exclues des cibles clientes.

## 3. Multi-mic

Brancher deux microphones physiques :

```bash
ambient-transcriber streams
ambient-transcriber status
```

Attendu : les deux micros portent `physical-input` et sont `capturing`.

## 4. Diarisation de session

Faire dialoguer deux personnes pendant plusieurs phrases, avec des pauses courtes (< 5 s), puis :

```bash
ambient-transcriber sessions
ambient-transcriber speaker-reconcile <ID>
ambient-transcriber speaker-map <ID>
ambient-transcriber session-show <ID>
```

Attendu :

- `session_speaker` conserve `chunk_N:SPEAKER_XX` ;
- `speaker_cluster` expose `S1`, `S2`, ... ;
- plusieurs labels bruts successifs peuvent appartenir au même cluster lorsque l'ancre acoustique les relie ;
- deux speakers différents d'un même `chunk_N` ne doivent jamais finir dans le même cluster.

Nommer un cluster :

```bash
ambient-transcriber speaker-set <ID> S1 Alexandre
ambient-transcriber session-show <ID>
```

Attendu : `speaker_display` vaut `Alexandre` pour les segments de `S1`.

## 5. Raffinement JSON

```bash
ambient-transcriber refine-session <ID>
```

Attendu : aucune erreur `Unterminated string` / `Expecting property name`; en cas de JSON provider invalide, fallback/split automatique sans écriture partielle.

## 6. Overlap forcé

Sur une parole continue > 30 s, vérifier qu'une zone de ~2 s est dupliquée puis masquée (`is_duplicate=1`) et que la timeline ne perd pas de mots à la frontière.


## 1.4 — quota refinement et profils vocaux

1. Raffiner une session : `ambient-transcriber refine-session <ID>`. Noter `provider_calls`.
2. Relancer immédiatement la même commande sans modification : attendu `provider_calls: 0` et `already_current > 0`.
3. Vérifier `ambient-transcriber refine-session <ID> --force` : des appels sont de nouveau effectués volontairement.
4. Après plusieurs minutes de voix diarizée : `ambient-transcriber speakers` doit afficher des profils avec `embedding_count > 0`.
5. Nommer un profil : `ambient-transcriber speaker-name <PROFILE_ID> Alexandre`, puis vérifier `session-show` sur une capture ultérieure.
6. Le WAV temporaire doit toujours être supprimé après STT/voiceprint selon la politique de rétention.

Le backend voiceprint portable est un signal de rapprochement local et non un mécanisme d'authentification biométrique. Valider les seuils sur plusieurs personnes/devices avant de considérer les associations automatiques comme fiables.


## 7. Buffer ASR 1.7

Après une conversation comportant plusieurs phrases courtes :

```bash
ambient-transcriber asr-stats --session <ID>
ambient-transcriber session-show <ID>
```

Attendu :

- `avg_vad_regions_per_chunk` est souvent > 1 sur une conversation hachée ;
- `avg_fresh_duration_seconds` se rapproche de 8–18 s plutôt que de 1–4 s ;
- aucun `input_duration_ms` ne dépasse environ 30 s ;
- `asr_chunk_enqueued` expose `flush_reason`, `vad_region_count`, `fresh_duration_ms`, `input_duration_ms`, `leading_overlap_ms` et `buffer_wait_ms` ;
- `asr_chunk_transcribed` expose `provider_latency_ms` et `realtime_factor`.

Pour un A/B temporaire, poser :

```toml
[audio]
asr_buffer_enabled = false
```

puis redémarrer le daemon. Le mode false doit retrouver le comportement VAD-direct historique.
