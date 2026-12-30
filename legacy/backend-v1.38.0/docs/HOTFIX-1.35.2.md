# Hotfix 1.35.2 — reconstruction du texte Vosk après diarisation

Backend : **1.35.2**  
API : **1.26.0 inchangée**  
SQLite : **v23 inchangé**

## Symptôme

Avec `local_vosk`, certains segments réécrits par la diarisation Sherpa pouvaient perdre les espaces entre les mots :

```text
donconaencoreplusdégradé...
```

Le résultat Vosk initial était correct. Le défaut apparaissait lors de la reconstruction d'un segment à partir de `words[]` après application des frontières de locuteurs.

## Cause

`diarization._join_words()` concaténait historiquement les champs `word` directement. Cette convention convient aux tokens faster-whisper qui portent souvent leur espace initial, mais pas aux mots Vosk, généralement fournis sans whitespace incorporé.

## Correctif

La reconstruction est désormais indépendante du moteur :

- les espaces explicitement fournis par un backend sont conservés ;
- lorsqu'aucun séparateur n'est fourni entre deux mots, Ambient en insère un ;
- la ponctuation fermante simple n'introduit pas artificiellement d'espace ;
- la normalisation finale des whitespaces reste appliquée.

Le correctif est générique et ne change pas le contrat STT.

## Régressions couvertes

Deux tests dédiés vérifient :

- `Vosk: ["donc", "on", "a", ...]` reste lisible après split diarisation multi-speaker ;
- `Whisper: [" Bonjour", " monde", " !"]` conserve la sémantique historique des espaces.

Aucun changement API/UI/SQLite n'est requis.
