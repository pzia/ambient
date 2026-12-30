# CCR-064 — Génération documentaire transactionnelle asynchrone

Statut : **Released** — backend 1.38.0 / API 1.29.0 / SQLite v25.

Le clic de génération ne dépend plus de la disponibilité immédiate du LLM. La requête HTTP persiste un job avec snapshot d'entrée puis retourne 202. Le daemon exécute les jobs, applique retry/backoff, déduplique une demande active équivalente et reprend les jobs interrompus après redémarrage.
