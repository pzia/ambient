# ADR-001 : Intégration de l'applet GNOME pour Ambient

- **Statut :** Proposition (à valider sur Ubuntu 26.04 réel)
- **Date :** 2026-12-30
- **Contexte :** Ticket #13 — applet GNOME P1 avec indicateur Record/Live et ouverture de l'UI.

## Résumé

Comparaison de deux approches pour afficher un indicateur dans la zone de notification
d'Ubuntu 26.04 (GNOME, Wayland) : **AppIndicator/StatusNotifier** via un script Python,
ou **extension GNOME Shell** en JavaScript.

**Choix proposé : AppIndicator/StatusNotifier avec un script Python standalone**, déployé
comme service systemd utilisateur. L'extension GNOME Shell reste une alternative si
AppIndicator s'avère indisponible ou non maintenu sur Ubuntu 26.04.

## Contexte et exigences

D'après `docs/GNOME_APPLET.md` et le ticket #13 :

- Indicateur visible dans la zone de notification, lisible en thèmes clair/sombre.
- Menu en français : état courant, Record (suspendre/reprendre), Live (indépendant),
  « Ouvrir Ambient », Diagnostics.
- Indépendance stricte Record/Live ; le backend reste autoritaire sur les états.
- Distinction requête en cours / succès / échec / timeout / inconnu.
- Resynchronisation après commande UI/CLI, reconnexion, redémarrage.
- Installation/désinstallation dans l'espace utilisateur, sans altération des données.
- Accessibilité clavier, états non fondés uniquement sur la couleur.
- Aucune donnée privée dans les notifications.
- Cible unique : Ubuntu 26.04 LTS (GNOME, Wayland).

## Options étudiées

### Option A — AppIndicator / StatusNotifier (script Python)

Un script Python utilise `pyappindicator` (ou `appindicator3`) pour créer un indicator
status-notifier. Le script communique avec l'API REST locale Ambient (loopback, jeton).

**Avantages :**
- Dépendances Python légères, cohérentes avec le stack existant (FastAPI, httpx).
- Le code métier (machine à états, client API) est réutilisable et testable unitairement
  sans bureau GNOME.
- Installation simple : fichiers dans `~/.local/share/ambient/`, service systemd utilisateur,
  lanceur dans `~/.local/bin`. Pas de dépendance à la version de GNOME Shell.
- StatusNotifier est un protocole inter-bureaux ; fonctionne aussi sous KDE/XFCE si besoin.
- Désinstallation propre : supprimer les fichiers utilisateur et désactiver le service.

**Inconvénients :**
- Ubuntu a historiquement promu Ayatana Indicators ; le support AppIndicator sur GNOME
  nécessite l'extension `appindicator` (fournie par Ubuntu mais potentiellement dépréciée).
- Accessibilité clavier limitée aux mécanismes du menu status-notifier (navigation
  standard du bureau, pas d'API Shell dédiée).
- Thème de l'icône dépend du support status-notifier du bureau.

### Option B — Extension GNOME Shell (JavaScript)

Une extension GNOME Shell enregistre un button dans le panel, avec menu PopupMenu.
L'extension appelle l'API REST locale via `Soup` (libsoup) ou un helper Python.

**Avantages :**
- Intégration native GNOME : panel, themes clair/sombre, navigation clavier Shell,
  notifications via les API Shell.
- Pas de dépendance à un daemon AppIndicator tiers.
- Meilleure intégration Wayland (l'extension tourne dans le processus Shell).

**Inconvénients :**
- Dépend forte de la version de GNOME Shell ; chaque mise à jour majeure d'Ubuntu peut
  casser l'extension (API Shell instables entre versions).
- Code JavaScript séparé du stack Python : duplication de la machine à états et du client
  API, tests plus difficiles sans GNOME.
- Installation/désinstallation via le système d'extensions GNOME (`~/.local/share/gnome-shell/extensions/`),
  moins aligné avec le reste d'Ambient (fichiers + systemd utilisateur).
- Debugging et tests automatisés plus complexes (pas de bureau GNOME en CI).

## Spike sur Ubuntu 26.04

**Non exécuté dans l'environnement de développement (pas de bureau GNOME disponible).**
La validation réelle (présence de la zone de notification, comportement Wayland,
accessibilité, installation/désinstallation) reste à faire sur Ubuntu 26.04 et est marquée
« non exécutée » dans les critères GNOME-01 à GNOME-10.

Points à vérifier sur le poste cible :
- Présence du support StatusNotifier/AppIndicator (extension `appindicator` d'Ubuntu).
- Comportement de `pyappindicator` sous Wayland.
- Compatibilité avec les mises à jour GNOME d'Ubuntu 26.04.

## Décision

**AppIndicator/StatusNotifier via script Python**, pour les raisons suivantes :

1. **Réutilisabilité du code** : la machine à états et le client API sont en Python,
   partagés avec les tests automatisés (CI), pas dupliqués en JavaScript.
2. **Installation cohérente** : suit le modèle existant d'Ambient (fichiers utilisateur +
   systemd utilisateur + lanceur `~/.local/bin`).
3. **Indépendance à GNOME Shell** : pas de dépendance à la version de Shell, réversible.
4. **Testabilité** : les parties automatisables (états, commandes, resync) sont testables
   sans bureau GNOME avec un backend simulé.

L'option B (extension GNOME Shell) reste documentée comme alternative de repli si
AppIndicator est indisponible sur Ubuntu 26.04. Le choix est **réversible** : l'architecture
(machine à états + client API Python) est indépendante du frontend d'indicateur.

## Conséquences

- Ajouter un package `ambient/applet/` avec la machine à états, le client API et
  l'indicateur AppIndicator.
- Ajouter des endpoints REST ciblés pour Record/Live (sans remplacer tout le settings).
- Fournir l'installation/désinstallation via `deploy/install.sh` et systemd utilisateur.
- Documenter la validation GNOME réelle comme « non exécutée » jusqu'à essai sur poste.
- Les tests automatisés couvrent la logique ; les critères GNOME-01 à GNOME-10 requiring
  un bureau réel sont marqués « à exécuter sur Ubuntu 26.04 ».
