# CCR-051 — Modularisation du daemon et de ses workers

Status: **resolved**
Created: **2026-09-08**
Breaking requested: **no**
Priority: **P2**
Depends on: **CCR-048, CCR-049**

Objectif : faire de `run_daemon()` un composition root et séparer :
- état/lifecycle ;
- capture manager/workers ;
- session coordinator ;
- processing worker ;
- batch worker ;
- spool/maintenance.

Aucun changement de comportement de capture ou de scheduling dans cette CCR.


---

## Backend decision

Status: **resolved**

Released in **backend 1.34.0 / API 1.25.0 (aucun changement public) / SQLite v23**.

La mise en œuvre reste additive et conserve les façades/interfaces publiques nécessaires à la compatibilité.
