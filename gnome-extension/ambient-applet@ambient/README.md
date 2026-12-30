# Ambient dans GNOME Shell

L’extension utilisateur affiche l’état envoyé par l’API locale. La capture et la
transcription se commandent séparément. « Ouvrir Ambient » utilise le lanceur
`~/.local/bin/ambient open`. Fermer le menu ou désactiver l’extension ne change
aucun réglage de capture.

## Essayer la version 2

Utiliser une session de test GNOME Shell 50 avec Ambient déjà installé,
les deux services actifs et la capture en pause. Sauvegarder le travail ouvert
avant de quitter la session. Si une ancienne extension est présente, commencer
par la désactiver avec `gnome-extensions disable ambient-applet@ambient`.
Désactiver aussi l’ancien service Python **uniquement s’il existe** avec
`systemctl --user disable --now ambient-applet.service`.

Depuis la racine des sources corrigées, dans la session de l’utilisateur concerné,
installer uniquement l’extension sans sudo ni mise à jour du cœur.

```bash
gnome-shell --version
ambient doctor --json
bash deploy/install-gnome-extension.sh
```

Fermer la session GNOME puis se reconnecter sous Wayland. Le verrouillage seul
ne recharge pas les modules JavaScript. Activer ensuite l’extension.

```bash
gnome-extensions enable ambient-applet@ambient
gnome-extensions info ambient-applet@ambient
```

Vérifier la version 2, l’état actif et la présence du bouton à droite.
Cliquer sur l’icône, essayer « Ouvrir Ambient », puis changer la transcription
pendant la pause. Comparer à `ambient doctor --json` après cinq secondes.
N’essayer l’enregistrement qu’avec l’accord de toutes les personnes audibles.
« Capture demandée, aucun flux » signifie que le cœur ne confirme aucun flux récent.
Si l’état est indisponible, contrôler les services avec
`systemctl --user is-active ambient-api ambient-core`. La session GNOME et les
services doivent utiliser le même XDG_DATA_HOME. Garder les journaux et jetons privés.

## Désactiver ou retirer

```bash
gnome-extensions disable ambient-applet@ambient
# Facultatif, pour enlever uniquement la copie utilisateur
gnome-extensions uninstall ambient-applet@ambient
```

Si le bureau ne démarre plus, depuis une console texte du même compte, déplacer
uniquement cette extension hors du répertoire chargé. Se reconnecter ensuite.

```bash
shell_dir="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell"
mv -T --no-clobber "$shell_dir/extensions/ambient-applet@ambient" \
  "$shell_dir/ambient-applet@ambient.disabled-$(date +%s)"
```

L’installateur conserve les anciennes copies différentes sous
`$shell_dir/ambient-applet@ambient.bak.<identifiant>`. Ne pas réactiver une
version ayant provoqué un plantage. L’interface web reste utilisable séparément.
