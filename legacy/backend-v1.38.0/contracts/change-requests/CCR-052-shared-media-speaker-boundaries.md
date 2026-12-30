# CCR-052 — Primitives média communes et frontières speaker/STT

Status: **resolved**
Created: **2026-09-08**
Breaking requested: **no**
Priority: **P2**
Depends on: **CCR-048**

Objectifs :
- centraliser les implémentations dupliquées de `clip_wav`/clip média et calculs temporels ;
- extraire le type `Voiceprint` et les primitives vectorielles dans un module neutre ;
- supprimer le cycle d'import `voiceprints <-> speaker_neural` ;
- conserver les mêmes backends et résultats acoustiques.


---

## Backend decision

Status: **resolved**

Released in **backend 1.34.0 / API 1.25.0 (aucun changement public) / SQLite v23**.

La mise en œuvre reste additive et conserve les façades/interfaces publiques nécessaires à la compatibilité.
