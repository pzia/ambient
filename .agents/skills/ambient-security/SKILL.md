---
name: ambient-security
description: Gestion des secrets, authentification locale, expurgation des logs, protection des données privées.
---

# Sécurité Ambient

Utiliser ce skill lorsqu'une tâche concerne les secrets, l'authentification, les permissions, l'expurgation ou la protection des données.

## Secrets

- Token principal : `~/.local/share/ambient/hot/token` (64 hex, mode 0600)
- Tokens clients MCP : hashés en SHA256, stockés dans `runtime` table
- Clés provider : stockées via `archive.publish()`, jamais en clair dans la config
- Jamais de secrets dans Git, logs, responses API, diagnostics ou support bundle

## Authentification

- `access.token()` : token principal (accès complet)
- `access.reader_token()` : token MCP legacy (lecture seule sur paths spécifiques)
- Clients MCP : tokens individuels, hashés, révocables
- Guard middleware : Host/Origin check + autorisation Bearer

## Permissions

- API loopback uniquement (127.0.0.1:8765)
- Host header doit correspondre à `127.0.0.1:8765`
- Origin header doit correspondre à `http://127.0.0.1:8765`
- Reader token : GET sur `/status`, `/sessions`, `/sessions/{id}`, `/sessions/{id}/raw`, `/sessions/{id}/documents`
- Clients MCP : mêmes permissions que reader token
- Main token : accès complet

## Expurgation

- Logs JSONL : pas de texte audio/transcript, prompts, pièces jointes, chemins privés, clés
- Diagnostics : rapport expurgé, pas de secrets
- Support bundle : ZIP expurgé
- Erreurs provider : ne pas répercuter prompts ou secrets

## Tests

- Tests d'autorisation (token valide/invalide, reader vs main, clients MCP)
- Tests d'expurgation (redaction des secrets dans logs)
- Tests de permissions (reader ne peut pas écrire, clients MCP révocables)
