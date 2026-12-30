# ADR-001 : Intégration de l'applet GNOME pour Ambient

- **Statut :** Abandonné (approche extension GNOME Shell non viable sur GNOME Shell 50)
- **Date :** 2026-12-30
- **Contexte :** Ticket #13 — applet GNOME P1 avec indicateur Record/Live et ouverture de l'UI.

## Résumé

Comparaison de deux approches pour afficher un indicateur dans la zone de notification
d'Ubuntu 26.04 (GNOME, Wayland) : **AppIndicator/StatusNotifier** via un script Python,
ou **extension GNOME Shell** en JavaScript.

**Résultat : les deux approches ont échoué sur Ubuntu 26.04 / GNOME Shell 50.1.**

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

**Résultat : ÉCHEC.** Le service D-Bus `org.freedesktop.StatusNotifierWatcher` n'est pas
fourni par GNOME Shell 50. L'extension `ubuntu-appindicators@ubuntu.com` est active mais ne
fournit pas ce service. Les appels `gdbus` retournent `ServiceUnknown`.

### Option B — Extension GNOME Shell (JavaScript)

Une extension GNOME Shell enregistre un button dans le panel, avec menu PopupMenu.
L'extension appelle l'API REST locale via `Soup` (libsoup).

**Résultat : ÉCHEC.** Multiple tentatives d'implémentation ont échoué sur GNOME Shell 50.1 :

1. **Imports ESM incorrects** : `import { Extension }` au lieu de `import * as Extension`,
   imports GI en named import au lieu de `gi://` protocol.
2. **GObject.registerClass avec PopupMenu.PopupMenu** : `TypeError: GObject.registerClass()
   used with invalid base class (is PopupMenu)`.
3. **Instanciation directe sans GObject.registerClass** : icône visible mais menu ne
   s'ouvre pas au clic.
4. **GObject.registerClass avec PanelMenu.Button + sourceActor** : crash du système,
   Ubuntu désactive les extensions utilisateur.

## Causes racines identifiées

- GNOME Shell 50 a des API internas instables et des changements de contrat ESM.
- `PopupMenu.PopupMenu` n'est pas une classe GObject extensible via `GObject.registerClass`.
- L'attachement d'un menu à un `PanelMenu.Button` est fragile entre versions de Shell.
- Le debugging sans bureau GNOME en CI rend les itérations lentes et risquées.

## Décision

**Abandonner l'approche applet GNOME pour l'instant.** Neither AppIndicator/StatusNotifier
ni extension GNOME Shell sont viables sur Ubuntu 26.04 / GNOME Shell 50.1 en l'état.

## Conséquences

- Le ticket #13 ne peut pas être livré en l'état sur Ubuntu 26.04.
- Le code de l'extension GNOME Shell (`gnome-extension/ambient-applet@ambient/`) est
  conservé dans le dépôt mais non fonctionnel.
- Une nouvelle approche doit être étudiée : peut-être une application GTK4/libadwaita
  avec une icône de statut, ou attendre une stabilisation des API GNOME Shell.
- Les endpoints REST Record/Live dans `ambient/api.py` restent valides et utilisables
  par d'autres clients (CLI, futur applet, etc.).
