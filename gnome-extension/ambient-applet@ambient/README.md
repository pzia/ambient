# Ambient — Extension GNOME Shell

Indicateur Ambient dans le panel GNOME : état Record/Live, commandes rapides,
ouverture de l'interface principale.

## Installation

### Prérequis

- Ambient installé et fonctionnel (API sur `http://127.0.0.1:8765`)
- GNOME Shell 48+ (Ubuntu 26.04)

### Installation manuelle

```bash
# Copier l'extension dans le dossier des extensions utilisateur
mkdir -p ~/.local/share/gnome-shell/extensions/
cp -r gnome-extension/ambient-applet@ambient \
  ~/.local/share/gnome-shell/extensions/

# Activer l'extension
gnome-extensions enable ambient-applet@ambient

# Recharger GNOME Shell (Wayland : se déconnecter/reconnecter)
# Sous X11 : Alt+F2, taper "r", Entrée
```

### Installation via le script

```bash
./deploy/install-gnome-extension.sh
```

## Utilisation

- **Icone dans le panel** : indique l'état (enregistrement, pause, injoignable, etc.)
- **Clic sur l'icône** : ouvre le menu avec :
  - État courant
  - Suspendre/Reprendre l'enregistrement (Record)
  - Activer/Désactiver la transcription en direct (Live)
  - Ouvrir Ambient
  - Diagnostics

## Désinstallation

```bash
gnome-extensions disable ambient-applet@ambient
rm -rf ~/.local/share/gnome-shell/extensions/ambient-applet@ambient
```

## Notes

- L'extension lit le token Ambient depuis `~/.local/share/ambient/hot/token`
- Elle communique avec l'API locale sur `http://127.0.0.1:8765`
- Aucun accès direct à SQLite ou aux fichiers audio
- Le backend reste l'unique autorité sur les états Record/Live
