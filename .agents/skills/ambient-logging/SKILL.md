---
name: ambient-logging
description: Journalisation structurée, expurgation des secrets et contenus privés, corrélation des identifiants.
---

# Logging Ambient

Utiliser ce skill lorsqu'une tâche ajoute de la journalisation, modifie les logs, les diagnostics ou le support bundle.

## Principe

Les journaux structurés portent des identifiants de corrélation mais **excluent par défaut** les secrets et contenus privés.

## Règles

- **Format** : JSONL ou journald, avec champs `event`, `level`, `timestamp`, `component`, `ids`, `duration`, `error_code`, `version`
- **Exclure** : texte audio/transcript, prompts, pièces jointes, chemins privés complets, clés/API, headers, URL avec credentials
- **Inclure** : identifiants de corrélation (session, job, version), codes d'erreur stables, durées, timestamps UTC
- **Secrets** : jamais dans les logs, responses API, diagnostics ou support bundle
- **Expurgation** : tester la redaction incluant les erreurs provider qui répercutent un prompt/secret

## Outils

- `ambient doctor --json` : rapport expurgé
- `ambient support-bundle` : archive ZIP expurgée
- `ambient logs` : journalctl filtré

## Tests

Vérifier que les logs ne contiennent aucun secret ou contenu privé. Tester la redaction des erreurs provider.
