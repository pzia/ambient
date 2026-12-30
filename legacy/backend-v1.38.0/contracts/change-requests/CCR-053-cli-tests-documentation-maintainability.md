# CCR-053 — CLI, topologie de tests et documentation d'architecture

Status: **resolved**
Created: **2026-09-08**
Breaking requested: **no**
Priority: **P2**
Depends on: **CCR-048, CCR-049, CCR-050, CCR-051, CCR-052**

Objectifs :
- découper `build_parser()` / `main()` en sous-commandes enregistrées par domaine ;
- conserver exactement les commandes CLI publiques ;
- organiser les nouveaux tests principalement par domaine plutôt que par numéro de release ;
- garder les `test_v*` historiques comme tests de compatibilité ;
- mettre à jour `ARCHITECTURE.md` comme document vivant et déplacer l'historique de versions dans ADR/changelog ;
- réduire progressivement le style compact multi-instructions et les captures d'exception trop larges.


---

## Backend decision

Status: **resolved**

Released in **backend 1.34.0 / API 1.25.0 (aucun changement public) / SQLite v23**.

La mise en œuvre reste additive et conserve les façades/interfaces publiques nécessaires à la compatibilité.
