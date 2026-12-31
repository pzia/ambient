
# Décision de validation de l’alpha

La feuille de route couvre tout le produit. Pour la première tranche, les conditions ci-dessous priment sur les objectifs de parité. Elles ne valent ni qualification du matériel ni autorisation de publier une stable.

Le suivi opérationnel est réparti entre #89 (campagne matérielle), #90 (corpus et qualité), #91 (diarisation/alignement), #92 (calibration/préemption) et #96 (supervision/contrats). Les tickets portent les rapports ; ce document conserve le protocole normatif.

## Provenance et redistribution

Le mainteneur a confirmé par écrit dans la conversation de revue nº 1 la redistribution sous MIT de tous les éléments originaux historiques et du nouveau code. La [licence racine](../LICENSE) couvre ces contributions, dans la limite de ses droits. Elle ne modifie aucune licence tierce. Ce tableau complète l’index historique figé, y compris les modules de main à la révision 8031974.

| Ensemble | Origine et droits | Distribution |
|---|---|---|
| Ambient 2, code, tests, documentation | Contributions du projet, MIT | Licence incluse dans l’archive et l’installation |
| backend 1.38.0 et VAD adapté | MIT, attribution historique conservée dans ambient/LICENSE.vad | Seule l’adaptation est compilée ou installée |
| UI 0.38.0 | Sources fournies par le mainteneur, MIT confirmé malgré l’absence de fichier autonome | Mémoire uniquement |
| STTLoop 0.4.4 | MIT, fichier LICENSE du module | Mémoire uniquement |
| Phone Bridge 0.3.6 | MIT confirmé par le mainteneur | Mémoire uniquement |
| TinyASR, Silero, CrispASR, Cohere et Whisper | Voir [versions, auteurs et licences](ALPHA.md#provenance-et-essai-cpu) | Téléchargements séparés à la demande, notices des fournisseurs conservées |
| Dépendances Python et interface | uv.lock et frontend/package-lock.json, licences des éditeurs respectifs | Examiner les notices des versions verrouillées avant redistribution des binaires |

Revue du répertoire historique à 8031974 sans exécuter son contenu. Les trois chemins absolus trouvés sous home dans les exemples de contrats utilisent le nom générique user. Aucun fichier audio, base SQLite, police ou image binaire repéré par extension. Aucun en-tête de clé privée ni jeton classique GitHub trouvé par recherche ciblée.

**Audit complet de l'historique Git réalisé (ticket #40, PR #42)** : les 43 commits accessibles et les artefacts de release ont été scannés pour détecter secrets, configurations privées, audio, transcriptions réelles, poids de modèles et chemins personnels sensibles. **Aucun secret détecté.** Méthode et résultats détaillés dans [SECURITY_AUDIT_GIT_HISTORY.md](SECURITY_AUDIT_GIT_HISTORY.md). Tout nouvel ajout nécessite sa propre revue.

## Périmètre et preuves

- P0 fonctionnel. Un flux PipeWire, Tiny français, correction sans interruption, conservation SQLite, document accessible par REST et MCP en lecture seule. La séparation des pistes reste nécessaire pour ne pas confondre deux sources.
- P0 opérationnel. L’installation et le diagnostic rendent le parcours reproductible. La reprise du spool, la rétention, l’export avant purge et le retour arrière protègent les données du poste existant. Les commandes de nettoyage restent séparées. Toute fonction expérimentale livrée doit respecter ces protections.
- P1 pour l’intégration GNOME. En P0, état, pause et reprise Record et Live restent accessibles dans la fenêtre. La présence permanente sur le bureau, le raccourci d’ouverture et les contrôles hors fenêtre sont évalués ensemble en P1.
- Nano, 2B, diarisation automatique, support USB et fournisseurs distants restent hors des prérequis du premier parcours. Les fonctions déjà disponibles restent testées. Aucune activation automatique des profils lourds.

### Éditeur

Lancer les tests Python puis tests/browser.sh après construction du frontend. Le test Playwright vérifie EDIT-01 à 03 avec Amelie, Nathalie, SUPERPRO, Unicode, sélection, undo/redo, ajout distant et rechargement. Une coupure réseau puis un conflit préservent le brouillon dans une copie. Les tests de reprise du spool et de réconciliation couvrent EDIT-04 et EDIT-06. Les opérations humaines restent identifiables dans SQLite. Aucun exemple n’est automatiquement étiqueté pour entraînement. Le test MCP stdio et l’export Markdown couvrent EDIT-05.

Pour R07, test_r07_two_tracks_correction_during_append garde deux identifiants audio distincts même si les noms initiaux sont identiques. Une correction qui se termine juste avant le séparateur de la seconde piste autorise la consolidation de cette seconde piste. Une modification ambiguë bloque la substitution. Le résultat brut reste consultable. Ces tests portent sur les attributions textuelles et les sources. Ils ne valident pas la reconnaissance acoustique des personnes. Les positions comptent les points de code Unicode, avec fins de ligne LF. Une arrivée tardive s’insère devant le prochain passage connu, ordonné par début puis identifiant. Un conflit non réconciliable reste explicite.

### CPU et qualité

Les [essais de fonctionnement](ALPHA.md#provenance-et-essai-cpu) donnent des RTF à froid de 8,70 pour Nano et 16,19 pour 2B sur une phrase synthétique. Décision pour chacun des deux profils, **non admis par défaut**. Sur AMD EPYC 9V74, quota de deux CPU et 8 Gio, la commande suivante a mesuré respectivement 0,388 s et 0,376 s entre la désactivation de Live et le retour du worker. Un essai par profil sur PCM artificiel, avec admission secteur forcée dans une base jetable. Aucun accès micro.

```bash
PYTHONPATH=. .venv/bin/python tests/preempt.py
```

La mesure couvre la sortie du processus lourd. Le délai jusqu’au prochain texte Tiny, les pertes audio, les pics RSS par profil et les p95 sur Ubuntu 26.04 restent à mesurer dans #89 et #92. Garder les deux profils non validés tant que cette campagne manque. Exécuter smoke.py séparément par profil, puis répéter au moins 30 fois sous charge contrôlée, sur secteur et sur batterie, en notant CPU, noyau, versions et température. Rapporter le p95 par rang supérieur, les temps de chargement, de libération et le maximum RSS. Pour accepter une activation par défaut, exiger zéro trame perdue, aucun écrasement humain et un retour au léger en moins de cinq secondes à chaque interruption. Une bonne transcription ne compense pas une perte audio.

Pour la qualité, réserver un corpus français indépendant autorisé, versionné par manifeste SHA-256 hors dépôt, séparé par locuteur des données de réglage. La constitution du corpus et les rapports sont suivis dans #90. Garder bruit, réunions et chevauchements comme strates distinctes. Sur les mêmes segments que Whisper Large-v3-Turbo Q5_0, appliquer normalize de smoke.py. Additionner les distances d’édition avant division par le total des mots ou caractères de référence. CER inclut les espaces normalisés. Plus bas est meilleur. Estimer les écarts appariés par 10 000 rééchantillonnages de sessions avec remise, graine 2026. Pour Nano et 2B consolidés, exiger une borne haute de l’intervalle bilatéral à 95 % au plus égale à zéro pour les deux écarts candidat moins Turbo. Tiny provisoire exige un RTF durable inférieur à un et publie ses métriques séparément. Aucun résultat de corpus humain revendiqué.

### Rétention

Un extrait est éligible après achèvement de tous ses jobs et expiration du délai ou pression sur le disque local. Un doublon sans job est traité dès son enregistrement. Une session épinglée ou un job non terminé interdit la décision de purge. La décision et le volume à nettoyer sont enregistrés ensemble avant suppression physique. Un volume débranché conserve son entrée de reprise. Les tests utilisent uniquement des répertoires isolés.
