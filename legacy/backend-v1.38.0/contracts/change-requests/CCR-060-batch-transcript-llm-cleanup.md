# CCR-060 — Nettoyage LLM des transcripts batch

Statut : **Released** — backend 1.37.0 / API 1.28.0 / SQLite v24.

## Besoin

Produire un transcript batch lisible sans perdre le brut, avec nettoyage LLM automatique, reprise après indisponibilité, option d'affichage des locuteurs et contexte documentaire.

## Décision

- Le transcript brut est persisté immédiatement et reste disponible.
- Le nettoyage LLM est activé par défaut et exécuté après la fin du STT batch ; il ne bloque pas la completion STT.
- Les longs transcripts sont découpés selon la fenêtre du modèle lorsque celle-ci est connue, sinon selon un budget conservateur configurable.
- L'état et la progression par blocs sont persistés ; retry avec backoff et reprise après restart.
- Les documents de contexte peuvent être injectés pour l'orthographe des noms, acronymes et vocabulaire, sans autoriser l'invention de contenu.
- `batch.transcript.include_speakers` contrôle uniquement le rendu final ; les informations speaker restent persistées.
- À succès, la version nettoyée devient le `document_id` courant ; `raw_document_id` conserve le brut et `cleanup_document_id` référence le nettoyé.

## API

`BatchTranscription` expose l'état du nettoyage et les identifiants brut/nettoyé. `SessionDocument` expose `variant = generated|raw|cleaned`.
