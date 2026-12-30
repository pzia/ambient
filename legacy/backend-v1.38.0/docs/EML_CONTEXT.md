# EML comme contexte de session — v1.20

Les attachments `.eml` / `message/rfc822` sont analysés entièrement localement avec le parseur MIME de la bibliothèque standard Python.

Le texte extrait contient `From`, `To`, `Cc`, `Date`, `Subject` et le corps quand ils existent. Pour `multipart/alternative`, `text/plain` est préféré. Si seul HTML est disponible, scripts/styles et balises sont supprimés sans exécution.

Les PJ binaires internes sont seulement décrites par nom/type/taille et ne sont jamais injectées implicitement dans le prompt. Pour exploiter une PJ comme contexte LLM, elle doit être ajoutée séparément à la session.

`enabled_for_llm=true` ne change pas la règle générale: seuls les attachments avec `extraction_status=ready` sont injectés.
