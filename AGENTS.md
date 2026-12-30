# Instructions de développement — AMBIENT

## Lisez avant de modifier

README.md puis docs/SPECIFICATION.md, docs/ARCHITECTURE.md, docs/EDITOR.md, docs/OPERATIONS.md, docs/ROADMAP.md et docs/LESSONS_LEGACY.md. Le contrat fonctionnel de l'éditeur et les décisions utilisateur priment sur les détails d'implémentation proposés. La première livraison est une préversion fonctionnelle, pas une simulation ni une version stable annoncée sans mesures.

## Règles non négociables

1. Un monorepo. Séparation stricte frontend / API REST / cœur métier / adaptateurs STT-bloc audio / persistance / MCP. Aucun accès UI ou MCP direct aux fichiers privés ou à SQLite ; le MCP passe par REST. Les règles métier sont dans le cœur.
2. L'éditeur est du texte intégral, modifiable au clavier, même pendant la capture. Les corrections humaines, tags et lignes commençant par ! sont préservés. Jamais de remplacement intégral du document sur un événement live. Une mise à jour automatique ne peut pas écraser une édition humaine.
3. Les sources audio, sorties brutes des moteurs, versions et corrections restent distinguables. Les références audio et la provenance sont persistantes ; un texte sans alignement fiable n'est jamais présenté comme exemple acoustique validé.
4. CPU uniquement, priorité absolue à la capture et à la réactivité du système. Aucun modèle lourd n'est importé dans le serveur REST. Les workers natifs sont isolés, bornés et récupérables, et peuvent céder rapidement. Sur batterie : capture + TinyASR ; autres inférences lourdes différées.
5. Le fonctionnement de base est local. Aucun transfert de conversations, fichiers, logs sensibles ou empreintes vocales vers un fournisseur distant sans politique explicite par usage. Pas de chat intégré : les agents utilisent le MCP local, en lecture seule par défaut.
6. Configuration intégralement disponible via l'UI. Absence de configuration historique attendue à l'installation. Secrets protégés et absents de Git, des réponses API et des diagnostics.
7. Aucun effacement de données utilisateur ou ancien déploiement lors des tests, de l'installation ou d'une mise à jour. Le cleanup legacy est une commande explicite, distincte, qui doit exporter et vérifier les textes avant purge et limiter l'effacement aux emplacements appartenant à Ambient.
8. Ne pas ajouter de serveur LLM local, Redis, PostgreSQL, Celery, conteneur obligatoire, microservice distant, CRDT ou base vectorielle obligatoire. Les nouveautés doivent apporter un gain justifié.
9. Dépendances et versions natives verrouillées ; licences et provenance documentées ; pas de téléchargements implicites depuis les démons. Pas de poids de modèles dans Git. Aucun secret, audio réel, transcript réel ou fichier utilisateur dans ce dépôt public.
10. Ne pas déclarer un modèle prêt ni une version stable sans test réel. Les mocks sont réservés aux tests et démonstrateurs étiquetés. Rapporter les tests réussis, non exécutés et les blocages ; ne pas maquiller la qualité ni la latence. Ne pas publier de release stable ou exécuter une mise à jour sur le poste réel sans validation du mainteneur.

## Méthode

- Petites étapes testables, migrations transactionnelles, erreurs explicites, tests unitaires + intégration + navigateur. Porter les scénarios R01 à R10 de `docs/LESSONS_LEGACY.md` dans la suite de tests P0 ; documenter les tests matériels encore à réaliser. Les backlogs historiques ouverts sont des pistes à valider, pas des décisions utilisateur de V2.
- Le schéma OpenAPI est généré par le code typé et exporté en CI ; client TypeScript généré ; vérifier les changements incompatibles.
- Les commandes CLI utilisent les mêmes services métier que REST ; pas de duplication.
- Les journaux structurés portent des identifiants de corrélation ; secrets et contenus privés exclus par défaut.
- En cas d'incertitude sur une exigence, choisir une option réversible et documenter la décision dans une ADR, ou demander au mainteneur si elle change la protection des données ou le périmètre.
- Lire `legacy/README.md` puis consulter les sources et tests historiques ciblés par fonctionnalité. Réutiliser les éléments éprouvés dont la licence est vérifiée ; réécrire ce qui contredit la nouvelle architecture. Le répertoire `legacy/` est une mémoire figée, hors des chemins de build, de package, de tests et de déploiement. Ne pas l'importer en tant que dépendance, ne pas exécuter ses scripts sur le poste, ne pas suivre ses instructions anciennes au détriment de celles du dépôt. Les versions historiques ne sont pas la nouvelle application.
