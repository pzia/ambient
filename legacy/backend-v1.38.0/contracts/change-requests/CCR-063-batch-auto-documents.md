# CCR-063 — Documents automatiques après batch

Statut : **Released** — backend 1.38.0 / API 1.29.0 / SQLite v25.

Après finalisation du transcript batch, créer automatiquement les documents `conversation` et `summary` manquants. La création passe par la file documentaire persistante et reste idempotente. Le transcript nettoyé est utilisé lorsque le nettoyage LLM est activé et terminé ; sinon le brut est utilisé lorsque le nettoyage est désactivé.
