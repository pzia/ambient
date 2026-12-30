# Frontend handoff — API 1.17.0 / batch offline

## Vue session

`GET /api/v1/sessions/{id}/documents` peut désormais renvoyer `mode=batch_transcript`. L'afficher dans la même zone Documents/PJ que les autres documents générés, avec `filename`, date et une action utilisant `download_url`.

Ne pas confondre ce fichier avec le transcript live : il s'agit d'une version alternative. Aucune correspondance 1:1 des segments n'est garantie.

## Statut batch

`GET /api/v1/batch/status` permet d'afficher : activation, fenêtre(s), `window_open`, pression live et derniers jobs. Les réglages restent dans `config.toml`; l'API 1.17 ne fournit pas de mutation de configuration.

## Historique / relance

`GET /api/v1/sessions/{id}/batch-transcriptions` liste les versions. `POST` en crée/réutilise une ; `{"force":true}` crée volontairement une nouvelle version identique. Un job `completed` expose `document_id`; la liste Documents fournit son `download_url`.

États : `pending | running | completed | failed`.
