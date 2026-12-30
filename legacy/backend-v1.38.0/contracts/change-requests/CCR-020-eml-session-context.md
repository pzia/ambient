# CCR-020 — Fichiers EML comme contexte documentaire de session

Status: resolved  
Delivered: Ambient Transcriber 1.20.0 / API 1.12.0  
Priority: P1  
Breaking: no

## Capability

Les attachments `.eml` / `message/rfc822` sont désormais extraits localement comme `source_document`, sans nouvel endpoint.

La représentation stable contient, lorsqu'ils existent, `From`, `To`, `Cc`, `Date`, `Subject` et le corps. Pour `multipart/alternative`, `text/plain` est préféré; à défaut, le HTML est converti en texte sans exécuter scripts/styles. Les encodages MIME usuels sont décodés par la bibliothèque standard Python.

Les pièces jointes binaires incluses dans l'e-mail ne sont jamais injectées implicitement dans le contexte LLM. Leur nom/type/taille peuvent être mentionnés dans le texte extrait.

Un `.eml` valide retourne `extraction_status=ready`, `empty` ou `error`, mais plus `unsupported`.
