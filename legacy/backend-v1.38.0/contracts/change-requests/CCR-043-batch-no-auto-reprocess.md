# CCR-043 — Ne pas relancer automatiquement le batch sur une session déjà traitée

Status: **resolved**
Requested by: **User / UI**
Created: **2026-09-08**
API target: **v1.21.0**
Backend target: **v1.30.0**
Breaking requested: **no**
Priority: **P1**

## 1. UX need

Une session qui possède déjà au moins une transcription batch terminée ne doit pas être retraitée automatiquement par `auto_enqueue_closed_sessions`.

Le retraitement d’une session déjà traitée doit devenir une action utilisateur explicite.

## 2. Requested behavior

Par défaut, l’auto-enqueue ignore toute session possédant déjà une version batch `completed`, même si le modèle ou la configuration batch a changé.

Une session déjà traitée peut être retraitée uniquement par une action explicite CLI/UI.

## 3. Proposed configuration

```toml
[batch]
auto_enqueue_closed_sessions = true
auto_reprocess_completed_sessions = false
```

Valeur recommandée par défaut : `false`.

## 4. Manual reprocessing

Le retraitement reste disponible explicitement, par exemple :

```bash
ambient-transcriber batch-enqueue --session 42 --force
```

ou via l’UI : **Session -> Batch -> Retraiter**.

## 5. Acceptance criteria

- [ ] Une session avec un batch `completed` n’est pas automatiquement ré-enfilée.
- [ ] Un changement de modèle/configuration ne déclenche pas à lui seul un nouveau batch automatique.
- [ ] Une session jamais traitée reste éligible à l’auto-enqueue.
- [ ] Le retraitement manuel reste possible.
- [ ] Le retraitement manuel crée une nouvelle version sans supprimer l’historique.
- [ ] L’UI expose explicitement l’action `Retraiter`.
- [ ] Le statut indique pourquoi une session a été ignorée par l’auto-enqueue.


## Backend decision

Resolved in Ambient Transcriber **1.30.0 / API 1.21.0 / SQLite v21**.
