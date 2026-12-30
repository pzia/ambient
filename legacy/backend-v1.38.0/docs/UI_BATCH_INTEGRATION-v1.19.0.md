# UI Batch Integration — API 1.19.0

1. Lire `GET /api/v1/batch/status`.
2. Utiliser `schedule.guarded_windows` pour « Batch si machine libre ».
3. Utiliser `schedule.unrestricted_windows` pour « Batch autorisé même en activité ».
4. Afficher `schedule.active_mode` (`closed|guarded|unrestricted`).
5. En `guarded`, afficher `schedule.block_reason` quand il n'est pas `none`.
6. Ne jamais inverser les bornes d'une plage traversant minuit.
7. Le champ racine `windows` est conservé uniquement pour compatibilité 1.18.
8. Le reste du comportement batch 1.18 (display_name, pending delete, documents, comparaison/promotion) reste inchangé.

Voir aussi `FRONTEND_HANDOFF-v1.19.0.md` et `openapi.yaml`.
