# Backlog CCR — état UI v0.38.0

Baseline contractuelle active : **API 1.29.0 / backend 1.38.0 / SQLite v25**.

## Couverture récente

| CCR | Backend | Nature | État frontend | UI |
|---|---|---|---|---|
| CCR-031 — Batch UI & observabilité | resolved | API + UX | intégré | 0.27 |
| CCR-032 — Start/Stop/Restart daemon | resolved | backend/CLI | N/A HTTP : aucun endpoint publié | documentation |
| CCR-033 — Titrage automatique | resolved | backend | intégré : refresh Session après transition batch | 0.27 |
| CCR-034 — Benchmark multi-échantillons | resolved | CLI/fichier | N/A UI : aucun endpoint HTTP publié | documentation |
| CCR-035 — Comparaison / promotion batch | resolved | API + UX | intégré | 0.27 |
| CCR-036 — Sélection STT CLI/API/UI | resolved | API + UI | intégré | 0.28 |
| CCR-037 — Fenêtres batch guarded/unrestricted | resolved | API + UI | intégré | 0.28 |
| CCR-038 — Édition structurelle des sessions | resolved | API + UI | intégré : split, merge, dry-run, audit | 0.29 |
| CCR-039 — Reset global apprentissage speaker | resolved | API + UI | intégré : acoustic/full, dry-run, génération | 0.29 |
| CCR-040 — Examen / benchmark performances API | resolved | backend/CLI | N/A UI : benchmark d'exploitation, aucun nouvel écran requis | documentation |
| **CCR-041 — Batch Run now** | **resolved** | API + UI | **intégré : Lancer maintenant / retraiter maintenant, audit run_now** | **0.30** |
| **CCR-042 — Arrêt / annulation batch** | **resolved** | API + UI | **intégré : pending→cancelled, running→cancelling→cancelled** | **0.30** |
| **CCR-043 — Pas de retraitement automatique déjà batché** | **resolved** | backend + UI | **intégré : action Retraiter explicite** | **0.30** |
| **CCR-044 — Merge + batch pending** | **resolved** | API + UI | **intégré : pending non bloquant, conséquences visibles, running/cancelling arrêtables** | **0.30** |
| **CCR-045 — Record / transcription live séparés** | **resolved** | API + UI | **intégré : contrôles indépendants fondés sur /capture/state** | **0.30** |
| **CCR-046 — Pagination des collections volumineuses** | **resolved (API 1.22)** | API + performance | **intégré : transcript cursor + pagination secondaire Documents/PJ/batch/structure/opérations speaker** | **0.32 / 0.34** |
| **CCR-047 — Cache HTTP / requêtes conditionnelles** | **resolved (API 1.23)** | HTTP + performance | **intégré : cache navigateur natif, ETag/304, aucun no-store global** | **0.32** |
| CCR-048 — Garde-fous maintenabilité | resolved | backend interne | N/A UI : aucun changement HTTP | documentation |
| CCR-049 — Modularisation persistance | resolved | backend interne | N/A UI : aucun changement HTTP | documentation |
| CCR-050 — Modularisation routing API | resolved | backend interne | N/A UI : aucun changement HTTP | documentation |
| CCR-051 — Modularisation daemon | resolved | backend interne | N/A UI : aucun changement HTTP | documentation |
| CCR-052 — Frontières média/speaker partagées | resolved | backend interne | N/A UI : aucun changement HTTP | documentation |
| CCR-053 — Maintenabilité CLI/tests/docs | resolved | backend interne | N/A UI : aucun changement HTTP | documentation |
| **CCR-054 — Reprise batch sûre après restart** | **resolved** | API + UI | **intégré : même batch_id/logical_key, badge de reprise, états actifs en liste Sessions** | **0.33** |
| **CCR-055 — Progression / ETA batch** | **resolved (API 1.25)** | API + UI | **intégré : progression, durées, chunks, RTF et ETA backend ; aucun calcul synthétique** | **0.34** |
| **CCR-056 — Persistance Record / Live au restart** | **resolved (API 1.26)** | sémantique backend + UI | **intégré : `/capture/state` reste l’autorité ; aucune réactivation Record supposée après restart** | **0.35** |
| **CCR-057 — Backend STT local Vosk** | **resolved (API 1.26)** | API additive + UI | **intégré : `local_vosk` libellé Vosk, sélection/catalogue existants réutilisés selon `selectable`** | **0.35** |
| **CCR-058 — Export Markdown brut du transcript** | **resolved (API 1.28)** | API + UI | **intégré : téléchargement direct, timestamps optionnels, aucune persistance/LLM** | **0.36** |
| **CCR-063 — Documents automatiques après batch** | **resolved (API 1.29)** | backend + UI | **intégré : jobs post-batch visibles, documents réconciliés sans clic utilisateur** | **0.38** |
| **CCR-064 — Génération documentaire asynchrone** | **resolved (API 1.29)** | API + UI | **intégré : HTTP 202, file persistante, polling, retry_wait, reused/deduplicated** | **0.38** |
| **CCR-065 — Cycle de vie checkpoints batch** | **resolved (API 1.29)** | backend interne | **N/A UI : aucune donnée temporaire de checkpoint exposée** | documentation |

## Règle de lecture

« resolved » décrit la décision/backend livré. « intégré » décrit la couverture UI réellement présente. Une CCR backend/CLI peut donc être resolved sans nécessiter de bouton frontend.

Le build ne considère une capacité comme disponible que si l'opération correspondante existe dans `contracts/current/openapi.yaml`; les handoffs et les backlogs ne créent jamais de faux endpoints.

## Gap contractuel

Aucun gap HTTP connu pour les capacités documentaires publiées. API 1.29 publie **109 opérations**, dont les deux GET de suivi des jobs documentaires. Les deux demandes batch encore ouvertes dans `BACKLOG.md` ne sont pas couvertes par le contrat courant : l’UI n’invente donc ni inhibition `manual_stop_until_unrestricted`, ni stratégie `batch_reuse` au split.
