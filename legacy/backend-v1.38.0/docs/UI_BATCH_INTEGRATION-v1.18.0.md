# UI Batch Integration — API 1.18.0

Document court à transmettre au projet UI avec le bundle de contrat.

1. Cartes batch : utiliser `display_name`, puis `state` et dates. Ne jamais utiliser le hash comme titre principal.
2. Planning : afficher `batch/status.windows` dans l'ordre reçu ; montrer `window_open` et `timezone`.
3. Diagnostic : si `config_source.stale`, signaler qu'un restart API est requis.
4. Pending : proposer `DELETE /api/v1/batch-transcriptions/{id}`.
5. Completed : conserver l'accès au document Markdown/PJ.
6. Session `Sans titre` : après completion, rafraîchir `GET /api/v1/sessions/{id}` car le backend peut avoir ajouté un titre.
7. Comparaison : `GET .../{id}/comparison`.
8. Promotion : faire d'abord `POST .../{id}/promote {"dry_run":true}`, demander confirmation, puis `dry_run:false` et rafraîchir le transcript.

Voir `FRONTEND_HANDOFF-v1.18.0.md` et `openapi.yaml` pour le détail contractuel.
