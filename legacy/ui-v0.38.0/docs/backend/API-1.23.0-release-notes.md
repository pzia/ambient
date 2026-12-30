# API 1.23.0 — Ambient Transcriber 1.32.0

API MINOR additive, SQLite **v21 inchangé**.

## CCR-047 — cache HTTP / requêtes conditionnelles

- `Cache-Control` n’est plus uniformément `no-store`.
- OpenAPI : `public, max-age=300`.
- `/storage` : `private, max-age=30, stale-while-revalidate=60`.
- catalogues STT : TTL 30 s ; catalogues probés STT/diarisation : TTL 5 s.
- GET métier mutables : `private, no-cache` avec `ETag` fort.
- `If-None-Match` permet `304 Not Modified` sans body.
- runtime, mutations, erreurs et previews audio conservent `no-store` ; SSE reste `no-cache`.
- CORS expose `ETag` et autorise `If-None-Match`.
- OpenAPI documente la politique de chaque GET via `x-ambient-cache-control`, les headers et les réponses 304.

Aucun payload métier existant n’est modifié. Un client 1.22 ignorant les mécanismes de cache reste compatible.
