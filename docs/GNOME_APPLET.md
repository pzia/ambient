# Applet GNOME — spécification fonctionnelle

## État de la version 2

Extension GNOME Shell facultative, suivi [#13](https://github.com/pzia/ambient/issues/13).
Voir le [guide d’installation, d’essai et de récupération](../gnome-extension/ambient-applet@ambient/README.md).
L’activation est volontaire. Pour un premier essai après un plantage, installer
seulement l’extension à partir des sources corrigées. L’ancien updater de #66
pouvait l’activer automatiquement.

Le menu interroge `GET /api/v1/status` toutes les cinq secondes et confirme les
commandes `PUT /api/v1/capture/record` et `PUT /api/v1/capture/live` par une relecture.
Le diagnostic détaillé reste dans les paramètres avancés de l’interface web.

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
- L'indicateur se resynchronise après reconnexion ou après une modification effectuée ailleurs. Il ne suppose jamais que le dernière commande envoyée a réussi.
- Une absence ou une panne de l'applet ne doit pas interrompre le backend. À l'inverse, elle doit rester compréhensible si le backend est indisponible.
- Aucun extrait de conversation, nom de locuteur, audio ou donnée privée affiché dans les notifications système par défaut.
- Pas de notification intrusive à chaque changement de parole ou tâche normale. Les notifications ponctuelles et leur politique de déclenchement sont une proposition à préciser ; réserver les alertes aux anomalies utiles, sans répétition excessive.
- Libellés français, états accessibles sans dépendre de la couleur, utilisation possible au clavier selon les mécanismes du bureau.

### Choix technique

L’[ADR-001](ADR-001-applet-gnome.md) explique le choix du bouton et du menu GNOME natifs.

## 7. Critères d’acceptation

Essai isolé avec les paquets Ubuntu 26.04 GNOME Shell et Mutter 50.1,
GJS 1.88, écran Wayland virtuel 1280 × 800, D-Bus de test, vraie API Ambient
et base temporaire. Aucun daemon de capture ni microphone. Les actions du menu
ont été déclenchées par une sonde de test. L’ouverture a également été exercée
avec un pointeur virtuel. Une session complète sur le portable reste à vérifier.

| ID | Vérification | Preuve et limite |
|---|---|---|
| GNOME-01 | Indicateur à l’ouverture de session | Bouton présent dans le Shell virtuel. Reconnexion physique à vérifier. |
| GNOME-02 | Pause et reprise | PUT et états vérifiés depuis le menu. Contrôler les flux micro avec consentement. |
| GNOME-03 | Quatre combinaisons Record/Live | Vérifiées côté API et dans le menu. |
| GNOME-04 | Changement externe | Contrôleur testé. Vérifier la synchro avec le navigateur du poste. |
| GNOME-05 | Ouvrir et fermer Ambient | Essayer le lanceur du poste et comparer les états avant et après. |
| GNOME-06 | Service indisponible | Erreur simulée et demande sans flux réel vérifiées. |
| GNOME-07 | Resynchronisation | Désactivation et réactivation dans le Shell virtuel. Vérifier après redémarrage des services. |
| GNOME-08 | Refus, erreur et timeout | Scénarios simulés du contrôleur. Vérifier le retour visuel en cas de panne. |
| GNOME-09 | Formes, thèmes et clavier | Vérifier les deux thèmes, Ctrl+Alt+Tab, flèches, Entrée et Échap sur le bureau cible. |
| GNOME-10 | Confidentialité et mise à jour | Tests XDG isolés, refus des liens et conservation de l’ancienne copie. Vérifier le retrait sur le poste. |

Tests reproductibles depuis la racine avec Node 24 et l’environnement de développement installé.

```bash
.venv/bin/pytest -q tests/test_capture_api.py tests/test_gnome_controller.py tests/test_gnome_extension_update.py
```

Ces tests automatisés couvrent le contrôleur, les routes et l’installation.
L’essai sous GNOME Shell est distinct de la CI.

## 8. Questions ouvertes

- Design exact des icônes et sémantique des signaux visuels.
- Comportement du clic sur l'icône et ordre définitif des commandes.
- Niveau de détail sur les traitements et seuils d'alerte.
- Besoin éventuel de raccourcis globaux ou de commandes supplémentaires.
- Périmètre minimum à anticiper dans P0 versus intégration durable P1 ; confirmer avec le mainteneur.
