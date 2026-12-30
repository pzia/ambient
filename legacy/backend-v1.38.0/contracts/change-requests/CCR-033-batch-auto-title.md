# CCR-033 — Titrage automatique des sessions par le batch

Status: **resolved**  
Backend target: **v1.27.0**

## Decision

Après transcription batch réussie, si le titre de session est `NULL`, vide ou exactement `Sans titre`, le backend dérive un titre court de l'ensemble du transcript batch et l'applique atomiquement.

Le mécanisme est déterministe et local (mots saillants, sans appel LLM). Il est **best-effort** : une erreur de titrage ne fait jamais échouer le batch. Un titre déjà présent n'est jamais remplacé, y compris par un batch ultérieur.

Le titre étant celui de la session, les endpoints session existants reflètent immédiatement la nouvelle valeur ; aucun champ UI spécifique n'est requis.
