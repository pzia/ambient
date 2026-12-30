# ADR-001 — Menu natif GNOME Shell

Décision révisée pour le [ticket nº 13](https://github.com/pzia/ambient/issues/13), P1.
La cible est Ubuntu 26.04 sous Wayland. Le service D-Bus StatusNotifierWatcher
était absent sur le poste testé. L’approche Python AppIndicator dépendait de ce
service. L’extension GNOME Shell évite cette dépendance, au prix d’une
vérification à chaque changement majeur du Shell.

## Risque et choix

La première extension a provoqué des erreurs de chargement, puis un menu
inaccessible. Un plantage a été signalé pendant les essais sur le poste cible.
La cause exacte de ce plantage reste inconnue.

Dans [GNOME Shell 50.1](https://github.com/GNOME/gnome-shell/blob/50.1/js/ui/panelMenu.js),
le constructeur de PanelMenu.Button installe le menu et le geste de clic.
setMenu détruit le menu déjà affecté. L’ancien code affectait d’abord le nouveau
menu puis le transmettait à setMenu, qui le détruisait. La version 2 instancie
le bouton standard et remplit son menu. Le Shell garde la gestion du clic,
du clavier, de l’ancrage et de la destruction des acteurs.

Le client GJS utilise Soup 3 en asynchrone sur la boucle locale, sans proxy ni
redirection. Il relit le jeton XDG à chaque requête. Le contrôleur attend
l’acquittement du PUT et relit le statut. Le nombre de flux récents distingue
la demande de capture de la capture effective. Une opération a un délai maximal
de quatre secondes par requête. La désactivation annule le travail restant.
Le lanceur officiel gère l’ouverture du navigateur. Les messages du Shell
ne contiennent ni données de session ni jeton.

## Réversibilité

L’installation dépose les fichiers sans modifier les préférences GNOME.
Une mise à jour réussie rafraîchit une copie existante. Une extension
désinstallée reste absente. La commande de désactivation et la procédure de
secours figurent dans le [guide utilisateur](../gnome-extension/ambient-applet@ambient/README.md).
La validation du bureau physique reste ouverte dans le [plan de test](GNOME_APPLET.md).
