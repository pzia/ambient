# Backlog UI — état v0.19.0

1. Préserver le scroll transcript lors des refresh API/SSE — **fait v0.2.0**, renforcé v0.8.0 avec refresh silencieux du contenu courant.
2. Speaker cliquable dans le transcript — **fait v0.2.0**.
3. Port API par défaut 8766 — **fait v0.2.0**.
4. Upgrade projet par ZIP + build + déploiement — **fait v0.2.1**, fiabilisé ensuite.
5. Workflow CCR → Contract Release → OpenAPI — **fait v0.2.2**.
6. Désidentifier un speaker — **fait v0.3.0 / API 1.1+**.
7. Empêcher la reproposition immédiate d'un mauvais auto-match rejeté — **pris en charge backend via CCR-001**.
8. Transcript compact `Nom : texte` et détail segments discret — **fait v0.4.0**.
9. Toggle temps relatif / horaire réel — **fait v0.6.0**.
10. UX Pause/Reprise, suspicion de double clic — **fait v0.8.0** : état optimiste immédiat, anti-double-clic, réconciliation `/health` temporisée sans retour visuel stale.
11. Démarrer explicitement une nouvelle session — **fait v0.7.0 / API 1.5.0 / CCR-007**.
12. Supprimer une session — **fait v0.7.0 / API 1.5.0 / CCR-007**.
13. Refresh empêchant le raffinement/réconciliation — **fait v0.8.0** : invalidations différées et refresh déjà en vol non appliqué si une interaction devient active.
14. Filtres Interlocuteurs sous forme de boutons — **fait v0.6.0**.
15. Refresh permanent gênant dans Interlocuteurs — **fait v0.8.0** : bannière d'invalidation + actualisation explicite silencieuse sans reconstruction du shell.
16. Accès direct Identifier / Désidentifier depuis le transcript — **fait v0.7.0** : menu contextuel `⋮` par speaker.
17. Vue Status synthétique incluant notamment les quotas API — **partiel v0.10.0** : vue synthétique livrée ; consommation/limite/reset restent impossibles car non exposés par API 1.7.0.
18. Feedback visuel Pause/Reprise après ACK — **fait v0.8.0** : `Pause en cours…` / `Reprise en cours…`, état attendu conservé après ACK, `/health` stale ignoré pendant la fenêtre de réconciliation.
19. Sélecteurs d’identification/fusion ne proposant que les profils inconnus — **corrigé v0.7.2** : chargement explicite `confirmed` + `unknown`, pagination et déduplication.
20. Éviter le refresh global après attribution/désidentification d’un profil dans une session — **fait v0.8.0** : mise à jour silencieuse du contenu de route, sans écran de chargement ni reconstruction de l’en-tête, avec scroll transcript préservé.
21. Compacter davantage le transcript : supprimer le `:` parasite, placer `ⓘ` sous l’horaire et conserver `Speaker : texte` sur la même ligne — **fait v0.8.1**.
22. Clic sur le nom du speaker : menu rapide avec profils validés déjà connus dans la session, puis entrée vers la modale complète — **fait v0.9.1**.
23. Propositions de rematch intégrées au transcript : nom proposé en italique, validation directe `✔` et rejet depuis le menu — **fait v0.9.1 / API 1.6.0**.
24. Iconiser les actions de session avec tooltips — **fait v0.10.0** : toolbar compacte, SVG inline, tooltips focus/hover, ARIA et état pending.
25. Actions Renommer / Supprimer directement dans chaque item de la liste — **fait v0.11.0**.
26. Pièces jointes accessibles en haut de la session, avec compteur/icône — **fait v0.11.0** via accès rapide et panneau droit.
27. Trier les speakers de session avec les identifiés en premier — **fait v0.11.0**.
28. Résumé / documents LLM accessibles en haut de session — **fait v0.11.0** via compteur/icône et panneau droit.
29. Revue UI Session avec colonne droite repliable (speakers/PJ/documents/audio) — **fait v0.11.0**.

## Stabilisation refresh — v0.8.0

- Les SSE restent des invalidations et ne remplacent jamais la source REST.
- Les refresh automatiques d'une session utilisent `refreshRouteInPlace()` : le contenu de `main` reste affiché pendant la lecture REST et n'est remplacé qu'une fois la nouvelle vue prête.
- Les refresh concurrents sont coalescés (`routeRefreshInFlight` / `routeRefreshQueued`).
- Si une interaction session démarre pendant qu'un refresh est déjà en vol, son résultat n'est pas appliqué ; l'invalidation est différée.
- Interlocuteurs conserve le modèle bannière + bouton `Actualiser`.
- Pause/Reprise utilise un état optimiste après ACK et réconcilie `/health` avec backoff pour éviter qu'une réponse stale n'annule le feedback visuel.

## API 1.6.0 active

- Cycle de vie explicite des sessions.
- Revue non destructive des doublons speakers.
- Speakers non résolus session-local (`speaker_profile_id=null`).
- `Health.provider_route` affiché lorsqu'il est fourni.
- API/Admin : **53/53 opérations**.
- CCR-008 : nettoyage contrôlé des profils speakers legacy avec dry-run obligatoire.
- CCR-009 : split manuel intra-segment en 2 à 8 parties et undo.
- CCR-010 : rematching itératif des speakers unresolved avec accept/reject humain.


## API 1.7.0 active

- CCR-011 : reconnaissance speaker portable/hybrid/neural optionnelle.
- Status reconnaissance, benchmark/calibration et reindex neural explicite.
- Aucun téléchargement implicite de modèle.
- Doublons speakers enrichis par preuves multi-modèles ; décision de fusion toujours humaine.
- API/Admin : **56/56 opérations**.


## API 1.8.0 active

- CCR-012 : état du stockage persistant et rétention audio de session.
- Retain/release explicites de l’audio et lecture WAV locale par flux.
- Le déplacement physique des données reste CLI-only et n’est pas simulé dans l’UI.
- API/Admin : **61/61 opérations**.


## Convergence UX — v0.12.0

30. Session comme workspace principal : synthèse + panneau droit à onglets — **fait v0.12.0**.
31. Unifier les interactions speaker autour du clic sur le nom — **fait v0.12.0**.
32. Unifier les propositions acoustiques/LLM — **fait v0.12.0** au niveau UX ; décisions toujours humaines.
33. Clarifier Raffiner/Réconcilier/Rematch — **fait v0.12.0** via libellés et tooltips orientés usage.
34. Distinguer Capture et STT — **fait v0.12.0** dans Status/Admin.
35. Status orienté action — **fait v0.12.0** ; quota détaillé en attente CCR-013.
36. Repenser Interlocuteurs en sous-vues — **fait v0.12.0**.
37. Pagination Sessions/Profils — **fait v0.12.0**.
38. Affectations exhaustives d’un profil — **en attente backend, CCR-014**.
39. Historique unifié des corrections depuis Session — **fait v0.12.0**.
40. Split multi-speaker accessible depuis la lecture — **fait v0.12.0**.
41. Simplifier PJ/Documents IA — **fait v0.12.0**.
42. Afficher clairement les PJ actives pour l’IA — **fait v0.12.0**.
43. Lecture audio retenue depuis une utterance — **fait v0.12.0**.
44. Retraitement depuis audio retenu — **en attente backend, CCR-015**.
45. Recherche limitée aux capacités contractées + deep-link segment — **fait v0.12.0**.
46. Dialogues/confirmations uniformisés — **fait v0.12.0**.
47. Généraliser mutations locales / réconciliation silencieuse — **renforcé v0.12.0**.
48. Activation par capacité OpenAPI — **fait v0.12.0**.
49. Découpage du runtime en modules — **engagé v0.12.0** (`api/state/capabilities/dialogs`).
50. Séparer Administration et Explorateur OpenAPI — **fait v0.12.0**.
51. Accessibilité menus/contextes et responsive — **renforcé v0.12.0** (Escape, clic extérieur, focus, onglets responsive).
52. Synthèse Session — **fait v0.12.0**.
53. Parcours de tests de convergence — **fait v0.12.0**.
54. Quotas provider détaillés — **en attente backend, CCR-013**.


## API 1.9.0 / v0.13.0

55. Catalogue des backends STT locaux et statut du moteur actif — **fait v0.13.0** (`provider`, `local_whisper`, `local_moss`).
56. Ne pas simuler la sélection d’un backend STT via HTTP — **fait v0.13.0** ; configuration locale `speech.backend` explicitée.
57. Onglet Interlocuteurs d’une session : une seule ligne par profil global utilisé, sans répéter les clusters locaux — **fait v0.13.0**.
58. Quota provider détaillé — **toujours en attente backend, CCR-013 proposée dans le handoff 1.9.0**.
59. Affectations exhaustives d’un profil global — **toujours en attente backend, CCR-014 proposée**.
60. Retraitement depuis audio retenu — **toujours en attente backend, CCR-015 proposée**.


## API 1.10.0 / v0.14.0

61. Catalogue des backends de diarisation locale (`off`, `sherpa_onnx`) — **fait v0.14.0**.
62. Status diarisation avec readiness, erreur et mode `best-effort / required` — **fait v0.14.0**.
63. Respecter la priorité des labels speakers natifs STT sur la diarisation externe — **fait v0.14.0** au niveau UX/observabilité.
64. Exposer le runtime STT binaire (`moss-transcribe.cpp`, binary/model_path/threads/durée) — **fait v0.14.0**.
65. Ne pas simuler la sélection STT/diarisation via HTTP — **fait** ; configuration locale + redémarrage explicités.
66. Quota provider détaillé — **fait v0.15.0 / API 1.11.0 / CCR-013 résolue**.
67. Affectations exhaustives d’un profil global — **fait v0.15.0 / API 1.11.0 / CCR-014 résolue**.
68. Retraitement depuis audio retenu — **fait v0.15.0 / API 1.11.0 / CCR-015 résolue**.


## API 1.11.0 / v0.15.0

69. Écoute contextuelle sur **chaque item de conversation** — **fait v0.15.0** : bouton ▶ toujours présent, désactivé avec tooltip si audio indisponible, choix de l’archive selon la source et arrêt à la fin du passage.
70. Réexamen des speakers : écouter un extrait avant Accepter/Rejeter — **fait v0.15.0** via sample preview protégée.
71. Réaffecter uniquement un passage lorsqu’un cluster regroupe deux personnes différentes — **fait v0.15.0 / API 1.11.0 / CCR-018 résolue**, avec historique et undo.
72. Quotas provider détaillés (`used/limit/remaining/reset/status/provenance`) — **fait v0.15.0**.
73. Affectations actives complètes d’un profil speaker avec provenance, contraintes et preview — **fait v0.15.0**.
74. Retraitement depuis l’audio retenu : dry-run, plan, lancement et suivi de jobs — **fait v0.15.0**.
75. « Cette personne n’est pas présente dans cette session » : désidentifier tous les clusters locaux associés au profil — **fait v0.15.0** côté UI par orchestration des DELETE existants ; les erreurs partielles sont signalées. **CCR-019 proposée** pour une mutation backend atomique.


## Dense Workspace / UI System — v0.16.0

76. Utiliser toute la surface écran et minimiser les marges/espacements — **fait v0.16.0** : layout fluide, tokens de densité, panneau droit restituant sa largeur au transcript.
77. Mutualiser la présentation des bouts de speech — **fait v0.16.0** avec `SpeechItem` partagé entre transcript, recherche, extraits de profil et réexamen.
78. Mutualiser les actions icônes/tooltips/ARIA — **fait v0.16.0** avec `IconAction` et registre SVG local offline.
79. Donner des actions speaker en un clic quand la portée est claire — **fait v0.16.0** : écoute, désolidarisation ciblée, désidentification directement visibles sur le passage.
80. Désolidariser rapidement un passage de `Sxx` — **fait v0.16.0** : mutation ciblée API 1.11, refresh silencieux et undo proposé sans confirmation intermédiaire.
81. Maximiser l’information dans l’en-tête de Session — **fait v0.16.0** avec indicateurs dynamiques interlocuteurs/PJ/documents/audio et états attention/erreur/actif.
82. Densifier la vue Sessions — **fait v0.16.0** : lignes compactes et Renommer/Supprimer directement accessibles.
83. Copier les productions LLM dans le presse-papiers — **fait v0.16.0** avec fallback local si Clipboard API indisponible.
84. Télécharger les productions LLM en `.md` — **fait v0.16.0** par Blob local, sans nouvelle API backend.
85. Homogénéiser le réexamen speaker avec le transcript — **fait v0.16.0** : même `SpeechItem`, extrait transcript, scores secondaires et écoute/accept/reject dans la même ligne.
86. Adapter la densité aux écrans tactiles — **fait v0.16.0** via `@media (pointer: coarse)`.
87. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre** : la couche de composants partagés est extraite en v0.16 ; les vues métier restent encore majoritairement orchestrées depuis `app.js`.


## Ressources Sessions / contexte — v0.17.0

88. Liste Sessions : distinguer et rendre actionnables les PJ de contexte, le résumé LLM et la conversation LLM — **fait v0.17.0** avec chargement paresseux des ressources visibles.
89. Upload `.eml` dans le contexte d’une conversation — **fait v0.17.0**, extraction locale garantie depuis **API 1.12 / v0.19.0 / CCR-020 résolue**.
90. Désidentification atomique d’un profil de toute une session — **fait v0.19.0 / API 1.12+ / CCR-019 résolue** ; fallback cluster-par-cluster supprimé.
91. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre**.

## Gouvernance / cycle de vie — v0.18.0

92. Corriger l’affichage de version UI et supprimer toute version codée en dur — **fait v0.18.0** : `package.json` alimente `src/generated/ui-meta.js`, le manifest de release et `build-info.json`; test de cohérence ajouté.
93. Arrêter un job de retraitement audio `pending/running` — **fait v0.19.0 / API 1.13.0 / CCR-023** (demande UI initialement numérotée CCR-021).
94. Continuer une session `closed` comme session courante uniquement si son enregistrement est encore disponible — **fait v0.19.0 / API 1.13.0 / CCR-022 résolue**, dans la Session et la liste Sessions.
95. Garantie d’extraction `.eml` en contexte LLM — **fait v0.19.0 / API 1.12+ / CCR-020 résolue**.
96. Désidentification atomique d’un profil de toute une session — **fait v0.19.0 / API 1.12+ / CCR-019 résolue**.
97. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre**.



## API 1.13.0 / v0.19.0

98. Activer les CCR 019/020/022 et l’annulation publiée comme CCR-023 — **fait v0.19.0**.
99. Comparer les modèles STT configurés sur le même audio sans modifier la session — **fait v0.19.0**, avec sélection d’archive, modèles, référence humaine optionnelle et historique auto-actualisé.
100. Empêcher le lancement d’un retraitement avec des paramètres différents du dry-run validé — **fait v0.19.0**, invalidation du plan sur changement et exécution du payload prévisualisé.
101. Continuer une session depuis la liste uniquement si une archive est encore disponible — **fait v0.19.0**, chargement audio paresseux limité aux sessions `closed/live_capture`.
102. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre**.


## v0.20.0 — API 1.14.0

92. **CCR-024 — stockage hot/cold** — ✅ v0.20.0 : hot/archive/staging + archive_on_close visibles sans faux signal de perte.
93. **CCR-025 — sources de capture persistantes** — ✅ v0.20.0 : inventaire, activation/désactivation explicite, source_key dans audio et retraitement.
94. **CCR-026 — routage STT hybride** — ✅ v0.20.0 : mode/route/raison/backlog/seuils, nouveaux jobs uniquement.
95. **CCR-027 — benchmark Whisper reproductible** — ✅ v0.20.0 : warmup, 1–5 répétitions, médiane, ranking vitesse et qualité conditionnelle.
96. **Découper les vues restantes hors de `app.js`** — ⏳ dette technique maintenue.

## v0.21.0 — Status Dashboard

103. Refonte de `/status` en dashboard dense avec synthèse permanente et sous-onglets **Vue d’ensemble / Traitement / Capture & audio / Système** — **fait v0.21.0**.
104. Règle UI transverse : **aucun JSON brut dans Status** ; toute donnée y est interprétée sous forme de libellés, valeurs, badges, tableaux compacts ou alertes — **fait v0.21.0**.
105. Mettre la **file de traitement STT** au premier niveau : pending, running, audio en attente, travail total, plus ancien pending, spool et route active — **fait v0.21.0** avec les agrégats API 1.14 ; la liste globale job/chunk ligne par ligne reste non contractée.
106. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre**.

## v0.22.0 — API 1.15.0 / Workspace

107. **CCR-028 — observabilité du garde anti-hallucination Whisper** dans Status → Traitement, sans JSON et sans exposer les suppressions comme transcript/erreur — **fait v0.22.0**.
108. **Onglets du panneau droit Session toujours visibles** : intégrés dans le frame de la colonne et sticky pendant le scroll — **fait v0.22.0**.
109. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre**.

## v0.23.0 — API 1.16.0 / routage historique

110. **CCR-029 — statistiques persistantes du routage STT hybride** dans Status → Traitement, avec `overflow_audio` comme jauge principale, raisons, transitions et décisions récentes — **fait v0.23.0**.
111. Respecter la **couverture historique des métriques texte** : afficher `coverage_percent` si `text_metrics.complete=false` et ne jamais présenter le % mots provider comme exhaustif — **fait v0.23.0**.
112. Afficher la **répartition local/API par session** dans l’onglet Audio via `GET /stt/routing/stats?session_id=…` — **fait v0.23.0**.
113. Poursuivre le découpage des vues hors de `app.js` — **à poursuivre**.

