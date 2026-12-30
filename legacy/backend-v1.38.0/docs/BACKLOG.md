# Backlog — Ambient Transcriber post 1.38.0

## Résolu en 1.37.0 / 1.38.0

- CCR-059 — externalisation documentaire.
- CCR-060 — nettoyage LLM du transcript batch, brut + nettoyé, contexte et reprise.
- CCR-061 — nouvelle session après trou réel de capture/suspend.
- CCR-062 — filtre `reference-benchmark --target`.
- CCR-063 — conversation + résumé automatiques après batch.
- CCR-064 — jobs documentaires transactionnels/asynchrones.
- CCR-065 — purge des checkpoints batch après finalisation.

## Ouvert — routage STT / LLM / transport

- Backends STT nommés comme unité de routage ; séparation connexion API / backend STT.
- Overflow explicitement activable et déclenchable sur dégradation RTF/latence du backend principal.
- Séparation overflow / failover.
- Backends LLM nommés et routage par usage (`refinement`, `documents`, `speaker_identity`).
- Validation au démarrage des références provider/backend et endpoint read-only de statut/capacités LLM.
- Compatibilité/migration des anciennes clés `provider + model`.
- Remplacement du transport provider historique par un client HTTP moderne avec pooling/keep-alive/timeouts.

## Frontend

- Corriger `relativeTimestamp is not defined` dans la fiche locuteur.
