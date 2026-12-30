import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {AmbientApi} from './api.js';
import {Controller} from './controller.js';

function openAmbient() {
    // Le lanceur officiel gère l'authentification du navigateur hors du Shell.
    const launcher = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'ambient']);
    const failed = () => Main.notifyError('Ambient', 'Impossible d’ouvrir l’interface locale.');
    try {
        const process = Gio.Subprocess.new([launcher, 'open'],
            Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
        process.wait_check_async(null, (child, result) => {
            try {
                child.wait_check_finish(result);
            } catch {
                failed();
            }
        });
    } catch {
        failed();
    }
}

export default class AmbientExtension extends Extension {
    enable() {
        // Le bouton possède déjà son menu, son geste de clic et la navigation clavier.
        this._button = new PanelMenu.Button(0.5, 'Ambient');
        try {
            const button = this._button;
            const icon = new St.Icon({style_class: 'system-status-icon'});
            button.add_child(icon);
            const state = new PopupMenu.PopupMenuItem('', {reactive: false, can_focus: false});
            button.menu.addMenuItem(state);
            button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            const record = button.menu.addAction('', () => this._controller.toggle('record'));
            const live = button.menu.addAction('', () => this._controller.toggle('live'));
            button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            button.menu.addAction('Ouvrir Ambient', openAmbient);

            this._controller = new Controller(new AmbientApi(), status => {
                button.accessible_name = `Ambient — ${status.title}`;
                state.label.text = status.title;
                icon.icon_name = status.icon;
                record.setSensitive(status.record !== undefined);
                live.setSensitive(status.live !== undefined);
                record.label.text = status.record === undefined ? 'Enregistrement' :
                    status.record ? 'Suspendre l’enregistrement' : 'Reprendre l’enregistrement';
                live.label.text = status.live === undefined ? 'Transcription en direct' :
                    status.live ? 'Désactiver la transcription en direct' : 'Activer la transcription en direct';
            });

            Main.panel.addToStatusArea(this.uuid, button);
            this._controller.refresh();
            this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 5, () => {
                this._controller.refresh();
                return GLib.SOURCE_CONTINUE;
            });
        } catch (error) {
            this.disable();
            throw error;
        }
    }

    disable() {
        if (this._timer)
            GLib.Source.remove(this._timer);
        this._timer = 0;
        this._controller?.close();
        this._controller = null;
        this._button?.destroy();
        this._button = null;
    }
}
