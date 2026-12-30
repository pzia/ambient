# Applet GNOME — spécification fonctionnelle

## Statut d'implémentation

> **⏸️ EN PAUSE — Approche non viable sur GNOME Shell 50.**
>
> Les deux approches étudiées ont échoué sur Ubuntu 26.04 / GNOME Shell 50.1 :
>
> - **AppIndicator/StatusNotifier (Python)** : le service D-Bus
>   `org.freedesktop.StatusNotifierWatcher` n'existe pas sur GNOME Shell 50.
> - **Extension GNOME Shell (JavaScript)** : multiple échecs d'implémentation
>   (imports ESM, GObject.registerClass, attachement du menu au panel).
>   La dernière tentative a causé un crash du système.
>
> **Le ticket #13 ne peut pas être livré en l'état.** Voir
> [ADR-001](ADR-001-applet-gnome.md) pour le détail des échecs.
>
> **Prochaines étapes possibles :**
> - Attendre une stabilisation des API GNOME Shell
> - Étudier une alternative (application GTK4/libadwaita avec icône de statut)
> - Réévaluer la cible (peut-être pas Ubuntu 26.04 / GNOME 50)

### Composants

| Composant | Chemin | Statut |
|---|---|---|
| Extension GNOME Shell | `gnome-extension/ambient-applet@ambient/` | ❌ Non fonctionnel (crash) |
| Endpoints REST | `ambient/api.py` | ✅ Valides (`PUT /api/v1/capture/record`, `PUT /api/v1/capture/live`) |
| Tests API | `tests/test_capture_api.py` | ✅ Passants |
| Tests updater | `tests/test_gnome_extension_update.py` | ⚠️ À réviser |
| ADR | `docs/ADR-001-applet-gnome.md` | 📝 Mis à jour (échecs documentés) |

### Installation

**Non applicable** — l'extension ne fonctionne pas sur GNOME Shell 50.

## 1. Besoin

Ambient doit rester contrôlable et compréhensible depuis le bureau Ubuntu, même quand son interface principale n'est pas ouverte. L'applet GNOME est le point d'accès permanent aux commandes usuelles de capture et à l'état de fonctionnement ; elle n'est pas un second écran de transcription ni une application autonome d'enregistrement.

**Statut :** les besoins de présence dans la zone de notification, d'état visible, de pause/reprise et d'ouverture de l'interface, ainsi que l'indépendance des commandes Record/Live, sont déjà établis dans SPECIFICATION.md et OPERATIONS.md. Les précisions d'ergonomie qui suivent sont des propositions de travail à valider avec le mainteneur ; elles ne sont pas présentées comme des décisions antérieures. L'intégration durable au bureau est actuellement classée P1 dans ROADMAP.md ; son périmètre et sa priorité ne sont pas modifiés ici.

## 2. Parcours principal

1. À l'ouverture de session Ubuntu, après activation explicite de la configuration initiale, Ambient démarre conformément à son paramétrage et affiche son indicateur dans le bureau.
2. D'un regard, l'utilisateur peut déterminer si la capture est active, en pause ou indisponible. Il ne doit pas avoir à ouvrir le navigateur pour vérifier si Ambient enregistre.
3. Depuis le menu de l'indicateur, il peut suspendre puis reprendre l'enregistrement, modifier séparément la transcription en direct et ouvrir l'interface principale.
4. Si le service ne répond pas, l'applet l'indique ; elle n'affirme pas que la capture est active lorsqu'elle ne peut pas le confirmer.
5. Fermer le navigateur ou l'interface principale ne met pas fin à la capture.

## 3. Informations visibles

Proposition : une icône compacte, lisible dans les thèmes clair et sombre, dont les variantes graphiques distinguent au minimum les états suivants. Ne pas s'appuyer uniquement sur la couleur.

| État | Indication |
|---|---|
| Capture active | Ambient enregistre/écoute les sources autorisées ; la capture est effectivement disponible. |
| Capture en pause | L'enregistrement est volontairement suspendu. |
| Initialisation ou transition | Ambient démarre ou applique un changement d'état ; l'état final n'est pas encore confirmé. |
| Dégradé | Le service est joignable, mais une anomalie affecte la capture ou un traitement. Le menu précise la nature du problème. |
| Indisponible / inconnu | Le service est arrêté, injoignable ou son état n'est plus fiable. |

La capture active ne signifie pas nécessairement qu'une personne parle à cet instant : le silence/VAD ne doit pas être confondu avec une pause volontaire. De même, une transcription différée ou désactivée ne doit pas être représentée comme un arrêt de la capture si le backend continue d'enregistrer.

Dans le menu, afficher des libellés lisibles pour Record et Live ainsi que le statut de la capture. Donner une indication concise lorsqu'un traitement est différé ou lorsqu'une erreur requiert l'attention de l'utilisateur. Les détails de diagnostic, files de traitements, sources et réglages restent dans l'interface principale.

## 4. Menu et commandes

Ordre proposé, à confirmer après essai sur le bureau cible :

| Élément | Comportement attendu |
|---|---|
| État d'Ambient | Synthèse non interactive de l'état réel du service ; anomalie visible si nécessaire. |
| Enregistrement (Record) | Commande explicite de suspension/reprise de la capture. |
| Transcription en direct (Live) | Commande indépendante d'activation/désactivation du traitement live. Elle ne modifie pas Record implicitement. |
| Ouvrir Ambient | Ouvre l'interface locale principale, sans lancement redondant des services. |
| Diagnostics | Proposition : raccourci vers l'écran de diagnostic existant, utile lorsque l'état est dégradé. |

Les commandes reflètent la dernière confirmation du backend, y compris si elles ont été actionnées depuis l'interface principale ou la CLI. Une requête en cours doit être distinguée d'une réussite. En cas d'échec, l'état reste fidèle au service et une erreur courte apparaît.

Les interactions supplémentaires (action du clic simple ou double, raccourcis clavier globaux, ouverture automatique d'une session précise, contrôles des sources individuelles, redémarrage du service, fermeture de l'applet) ne sont pas arbitrées. Ne pas associer implicitement la fermeture de l'applet à l'arrêt d'Ambient ou à la suppression de données.

## 5. Règles d'indépendance Record / Live

- Record commande l'acquisition audio ; Live commande la transcription immédiate. Modifier l'un ne doit pas modifier l'autre de manière cachée.
- Record actif et Live désactivé : la capture se poursuit selon la politique de stockage et de traitements différés définie pour Ambient.
- Record suspendu et Live activé : Live peut rester configuré comme actif pour la reprise, mais l'interface ne suggère pas qu'un nouvel audio est actuellement capturé.
- Les états persistants, l'état effectif et les transitions sont ceux du backend ; l'applet n'en conserve pas une seconde vérité indépendante.
- La granularité exacte de la pause (toutes sources, dérogations) et le comportement des travaux déjà démarrés restent déterminés par le cœur métier, pas par l'applet.

## 6. Intégration et robustesse

Exigences fonctionnelles :

- Présence dans la zone de notification du bureau Ubuntu 26.04 GNOME cible, sans fenêtre principale permanente.
- Démarrage avec la session de bureau selon la configuration utilisateur ; reprise après redémarrage de l'applet ou du service, sans instance dupliquée.
- Communication via la même API locale et les mêmes règles métier que l'UI et la CLI ; pas de capture directe, lecture SQLite directe ou nouvelle configuration parallèle.
- L'indicateur se resynchronise après reconnexion ou après une modification effectuée ailleurs. Il ne suppose jamais que la dernière commande envoyée a réussi.
- Une absence ou une panne de l'applet ne doit pas interrompre le backend. À l'inverse, elle doit rester compréhensible si le backend est indisponible.
- Aucun extrait de conversation, nom de locuteur, audio ou donnée privée affiché dans les notifications système par défaut.
- Pas de notification intrusive à chaque changement de parole ou tâche normale. Les notifications ponctuelles et leur politique de déclenchement sont une proposition à préciser ; réserver les alertes aux anomalies utiles, sans répétition excessive.
- Libellés français, états accessibles sans dépendre de la couleur, utilisation possible au clavier selon les mécanismes du bureau.

### Choix technique

Voir [ADR-001](ADR-001-applet-gnome.md) pour le détail des échecs.

**Statut actuel :** les deux approches (AppIndicator/StatusNotifier et extension GNOME Shell)
ont échoué sur Ubuntu 26.04 / GNOME Shell 50.1. Le ticket est en pause.

## 7. Critères d'acceptation

| ID | Vérification | Statut |
|---|---|---|
| GNOME-01 | Indicateur visible à l'ouverture de session sur Ubuntu cible. | ❌ Non réalisable (approche abandonnée) |
| GNOME-02 | Record suspend/reprend depuis le menu ; état cohérent applet/UI/backend. | ❌ Non réalisable (approche abandonnée) |
| GNOME-03 | Live indépendant de Record ; quatre combinaisons vérifiées. | ✅ Automatisé (API testée) |
| GNOME-04 | Modifications UI/CLI reflétées sans redémarrage. | ❌ Non réalisable (approche abandonnée) |
| GNOME-05 | Ouverture/fermeture UI sans changement involontaire de capture. | ✅ Par construction (backend indépendant) |
| GNOME-06 | Backend injoignable : aucune capture active non confirmée. | ✅ Automatisé (API testée) |
| GNOME-07 | Redémarrages avec resynchronisation, sans doublon ni perte. | ❌ Non réalisable (approche abandonnée) |
| GNOME-08 | Refus, erreur, timeout visibles, sans succès fictif. | ✅ Automatisé (API testée) |
| GNOME-09 | Thèmes clair/sombre, clavier, états non fondés sur la couleur. | ❌ Non réalisable (approche abandonnée) |
| GNOME-10 | Aucune donnée privée dans notifications ; update/désinstallation sans perte. | ✅ Automatisé (libellés testés) |

Légende : ✅ automatisé · ❌ non réalisable (approche abandonnée).

## 8. Questions ouvertes

- Faut-il attendre une stabilisation des API GNOME Shell 50+ ?
- Faut-il étudier une alternative (application GTK4/libadwaita avec icône de statut) ?
- Faut-il réévaluer la cible bureau (peut-être pas Ubuntu 26.04 / GNOME 50) ?
- Les endpoints REST Record/Live restent-ils la base pour un futur client ?
