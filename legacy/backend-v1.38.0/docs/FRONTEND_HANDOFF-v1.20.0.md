# Frontend handoff — API 1.20.0 / backend 1.29.0

## À intégrer

### CCR-038 — Sessions : Couper / Regrouper

Afficher les actions seulement lorsque les routes correspondantes sont présentes dans l’OpenAPI runtime. Le parcours doit toujours commencer par un `dry_run:true`, présenter compteurs, audio, documents/PJ, batchs et warnings, puis seulement envoyer `dry_run:false` après confirmation.

- Split : `POST /api/v1/sessions/{session_id}/split`, frontière canonique `before_segment_id`.
- Merge : `POST /api/v1/sessions/merge`, exactement deux sessions, `order` explicite.
- Audit : `GET /api/v1/session-structure-operations` et `GET /api/v1/session-structure-operations/{operation_id}`.
- Après succès, rafraîchir la liste et ouvrir les nouvelles sessions. Une source avec `superseded_by_operation_id` reste historique/audit.

Ne jamais découper/concaténer l’audio, déplacer les segments, documents/PJ ou batchs côté navigateur.

### CCR-039 — Interlocuteurs : reset apprentissage

Surface recommandée : **Interlocuteurs → Maintenance → Réinitialisation de l’apprentissage**.

- Action principale : `scope=acoustic` — « conserver les noms, oublier les empreintes ».
- Action destructive séparée : `scope=full` — oublie aussi les identités/affectations actives.
- Toujours faire le dry-run, montrer les compteurs, puis confirmer.
- Après succès, rafraîchir Interlocuteurs et `GET /api/v1/speaker-recognition/status`.
- Ne jamais utiliser `reindex` comme équivalent du reset.

## Versions

- API : 1.20.0
- Backend minimal : 1.29.0
- SQLite : v20
- API 1.19 reste compatible ; évolution additive.
