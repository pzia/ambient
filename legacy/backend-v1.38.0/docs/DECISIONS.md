# Décisions d'architecture

## ADR-001 — Capture passive PipeWire
Lire le micro et les monitors sans imposer un périphérique virtuel global.

## ADR-002 — Deux flux indépendants
Microphone et sortie système sont des sources potentiellement multi-locuteurs; aucune identité n'est déduite de la source.

## ADR-003 — Audio éphémère
Les WAV live sont uniquement dans XDG runtime, avec rétention et quota stricts.

## ADR-004 — Providers génériques
Le domaine ne connaît aucun fournisseur précis. Le texte sélectionne un provider nommé dans la configuration ; depuis 1.16, le STT sélectionne une abstraction `provider | local_whisper | local_moss`.

## ADR-005 — Pas de preflight avant chaque requête
Le premier appel métier sert de signal réel. Après panne, un circuit breaker évite les appels répétés et effectue une sonde seulement au terme du cooldown.

## ADR-006 — SQLite comme DB et queue
Pas de broker externe pour la première architecture mono-poste.

## ADR-007 — Régions VAD max 30 s
Le silence clôture une région VAD plus tôt; 30 s limite seulement la parole continue. Depuis la 1.7, une région VAD n'est plus nécessairement équivalente à un appel STT.

## ADR-008 — Labels speaker non globaux
Chaque requête live reçoit un namespace propre; l'identité persistante sera une couche distincte.

## ADR-009 — Services non versionnés
Les unités systemd ont un nom stable. La version n'existe que dans le répertoire de release et le package.

## ADR-010 — Le VAD ne pilote pas directement le STT
Depuis la 1.7, le VAD décrit les régions de parole et un buffer ASR distinct décide quand former un appel provider. Par défaut : 8 s minimum souhaité, 18 s cible, 30 s max. Une phrase courte isolée reste flushée après un timeout borné.

Le buffer fonctionne en single-pass : il n'effectue pas de retranscriptions provisoires successives du même audio, afin de préserver le quota et la simplicité avec les providers de transcription par fichier.

## ADR-011 — Overlap au niveau ASR, pas multiplication des overlaps VAD
Les overlaps internes produits par le VAD sont retirés avant agrégation. Un unique contexte borné peut être réinjecté entre deux chunks ASR successifs, avec conservation du silence réel pour maintenir les timestamps.


## ADR-012 — STT local derrière une interface normalisée
Le stockage et les couches speaker ne dépendent d'aucun runtime ML. Un backend STT doit produire la même forme `text/language/segments`. `faster-whisper` est une dépendance optionnelle explicite ; MOSS reste hors-processus sur loopback.

Le backend historique `provider` reste le défaut afin que la mise à jour 1.15 → 1.16 ne change pas le comportement d'une installation existante. Les téléchargements de modèles locaux ne sont jamais implicites par défaut.

## ADR-013 — Un backend déclaré local ne peut pas exfiltrer l'audio
`local_moss` n'accepte que `localhost`, une adresse 127.0.0.0/8 ou `::1`. Utiliser un serveur distant requiert volontairement le backend `provider`, avec ses règles de secrets/routage réseau explicites.

## 2026-08-29 — Diarisation binaire indépendante du STT

`sherpa_onnx` est le backend externe de diarisation 1.17. Les speakers natifs STT sont autoritaires ; la diarisation externe ne sert que lorsque le backend STT n'en fournit pas. `local_moss` conserve son ID mais `moss-transcribe.cpp` + GGUF devient le runtime recommandé, avec compatibilité serveur 1.16.

## 2026-09-03 — Plan de contrôle prioritaire sous charge locale

Les GET UI/API ne doivent jamais déclencher de migration ni de `PRAGMA integrity_check`. Le daemon et l'API utilisent un cache d'initialisation par processus, les lectures chaudes sont `query_only`, et le daemon a une priorité CPU légèrement inférieure à l'API. Les runtimes locaux hors-processus peuvent imposer leur propre limite de concurrence ; MOSS C++ vaut 1 par défaut.
## 2026-09-06 — Autorité speaker acoustique au niveau segment

Cette décision remplace la règle du 2026-08-29 selon laquelle les speakers natifs STT étaient autoritaires.

La diarisation et l'identification sont séparées. `segment.speaker` / `session_speaker` est un signal local de provenance et de bootstrap ; il n'est plus autorisé à propager une identité globale ni à imposer qu'un même label brut corresponde à une seule voix. La diarisation externe peut être exécutée même en présence de speakers natifs afin de raffiner les frontières, sans écraser le label natif.

Pour chaque segment suffisamment exploitable, les embeddings acoustiques décident du `speaker_cluster` Sx. Un match fort peut réunir deux labels bruts différents ; une incompatibilité forte peut scinder deux segments portant le même label brut. En cas d'ambiguïté, le système s'abstient et garde le prior provider avec une confiance faible. Les corrections humaines restent autoritaires et ne sont jamais écrasées par une réconciliation ultérieure.

