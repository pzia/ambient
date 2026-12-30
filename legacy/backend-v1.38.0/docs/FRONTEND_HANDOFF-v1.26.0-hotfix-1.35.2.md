# Frontend handoff — API 1.26.0 / backend 1.35.2

SQLite : **v23 inchangé**. Contrat API : **aucun changement par rapport à 1.26.0**.

## Hotfix transcription Vosk + diarisation

La 1.35.1 pouvait afficher certains segments Vosk diarizés avec les mots concaténés sans espace. Le backend 1.35.2 corrige uniquement la reconstruction textuelle des groupes `words[]` après découpage par diarisation.

Aucune adaptation frontend n'est nécessaire. Les segments renvoyés par l'API conservent le même schéma ; seule leur valeur `text` est corrigée.

Les transcriptions déjà persistées avec des mots concaténés ne sont pas réécrites automatiquement par ce hotfix. Un retraitement explicite est nécessaire si l'utilisateur veut les corriger.
