# Continuer une session fermée — API 1.13.0

`POST /api/v1/sessions/{session_id}/continue` réactive une session `live_capture` fermée si au moins une archive historique est encore disponible.

```json
{"replace_active": false}
```

Le même `session_id` est conservé. `started_at` reste historique, `ended_at` repasse à `null`, et les nouveaux timestamps transcript restent relatifs au `started_at` original : le hiatus réel est donc visible dans la timeline.

Une nouvelle période de capture crée une nouvelle archive WAV; les archives historiques ne sont pas concaténées ni réécrites.

Si une autre session live est active, `replace_active=false` retourne `active_session_conflict`. Avec `true`, le daemon flush les buffers ASR, ferme la session courante et réouvre la cible dans une transaction SQLite unique.

Pendant l'ACK daemon, un lease `continue-transition` protège la session contre une purge rolling. `GET /api/v1/sessions/{session_id}/audio` expose temporairement `retention_protected` et `retention_protection_reasons`.

## Suspension et trou réel de capture (1.37.0)

La frontière d'inactivité repose aussi sur l'heure murale de la dernière capture. Une suspension/hibernation ou interruption du daemon supérieure ou égale à `daemon.session_idle_close_seconds` clôt donc la session avant la prochaine capture, même si la boucle monotonic n'a pas tourné pendant la veille.
