# Performance API — API 1.21.0

Commande de référence :

```bash
ambient-transcriber api-benchmark --iterations 50 --warmup 5
```

Le rapport contient, par endpoint, `min`, `p50`, `p95`, `p99`, `max`, le statut HTTP logique et la taille JSON du dernier payload. Le classement `ranking_by_p95` permet de cibler les chemins à profiler en priorité.

Le mode est `in_process_dispatch` : il mesure principalement SQLite, construction métier et sérialisation des réponses, sans inclure le coût socket/HTTP. Pour un benchmark end-to-end, exécuter ensuite un outil HTTP externe contre le service réel avec les mêmes routes et la même base.


## Extension API 1.22 — transcript long

`ambient-transcriber api-benchmark --session-id <id>` ajoute le transcript complet et la première page `limit=200`, ce qui permet de comparer p50/p95/p99 et `response_bytes` sur une session longue.
