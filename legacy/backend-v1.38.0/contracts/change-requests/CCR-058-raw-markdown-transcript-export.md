# CCR-058 — Export Markdown brut du transcript

Backend target: **v1.36.0**  
API target: **v1.27.0**  
SQLite: **v23 inchangé**

## Besoin

Permettre au frontend d'exporter la transcription telle qu'exposée par Ambient sans dépendre d'un LLM, d'un provider distant ou d'un `SessionDocument` généré.

## Contrat

```http
GET /api/v1/sessions/{session_id}/transcript.md
GET /api/v1/sessions/{session_id}/transcript.md?timestamps=false
```

La réponse `200` est `text/markdown; charset=utf-8` avec `Content-Disposition: attachment`.

Le rendu :

- reprend uniquement les segments visibles, actifs et non dupliqués ;
- respecte l'ordre chronologique ;
- conserve le texte d'affichage existant (`refined_text`, sinon `final_text`, sinon `raw_text`) sans reformulation ;
- conserve le nom/cluster de locuteur disponible ;
- inclut les timestamps relatifs par défaut ;
- n'effectue aucun appel LLM et ne persiste aucun document.

Erreurs : `404 session_not_found`, `409 empty_transcript`, `400 invalid_query`.

## Compatibilité

Ajout API MINOR. Aucun changement SQLite. Les routes transcript JSON et documents LLM existantes restent inchangées.
