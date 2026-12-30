# Maintenabilité — Ambient Transcriber 1.34.0

Cette release poursuit les extractions engagées en 1.33 sans modifier les interfaces publiques.

## Daemon (CCR-051)

`daemon.py` est désormais le composition root et la façade de compatibilité. Les responsabilités sont séparées dans :

- `daemon_state.py` — état et métriques du daemon ;
- `daemon_sessions.py` — coordination des sessions ;
- `daemon_capture.py` — capture workers/manager ;
- `daemon_processing.py` — processing live ;
- `daemon_batch.py` — worker batch.

Les imports historiques depuis `ambient_transcriber.daemon` restent supportés.

## Média / speaker (CCR-052)

`media.py` centralise les primitives de découpage WAV utilisées par batch, reprocessing, comparaison STT, benchmark et édition structurelle. `speaker_vectors.py` porte le type `Voiceprint` et les opérations vectorielles neutres ; `speaker_neural.py` ne dépend plus de `voiceprints.py`.

## CLI / tests / docs (CCR-053)

`cli_registry.py` regroupe les déclarations de sous-commandes par domaine tout en conservant les commandes publiques. Les nouveaux contrôles `test_batch_progress.py` et `test_maintainability_domains.py` sont organisés par domaine ; les `test_v*` restent des tests historiques de compatibilité.

Les garde-fous d’architecture verrouillent notamment `daemon.py <= 500` lignes et `cli.py <= 550` lignes, en plus des frontières SQLite/API déjà suivies.
