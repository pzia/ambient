// Ambient — Extension GNOME Shell (GNOME 48+)
// Indicateur Record/Live dans le panel, avec menu de commandes.

import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import GObject from 'gi://GObject';
import St from 'gi://St';
import Soup from 'gi://Soup?version=3.0';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as Extension from 'resource:///org/gnome/shell/extensions/extension.js';

const API_URL = 'http://127.0.0.1:8765';
const POLL_INTERVAL = 5000;

function getTokenPath() {
    const home = GLib.get_home_dir();
    return GLib.build_filenamev([home, '.local', 'share', 'ambient', 'hot', 'token']);
}

function readToken() {
    try {
        const file = Gio.File.new_for_path(getTokenPath());
        const [, contents] = file.load_contents(null);
        return new TextDecoder().decode(contents).trim();
    } catch (e) {
        return null;
    }
}

function iconForConnection(connection) {
    switch (connection) {
        case 'active': return 'media-record-symbolic';
        case 'paused': return 'media-playback-pause-symbolic';
        case 'busy': return 'system-run-symbolic';
        case 'error': return 'dialog-warning-symbolic';
        case 'offline': return 'network-offline-symbolic';
        default: return 'dialog-question-symbolic';
    }
}

function labelForState(state) {
    switch (state.connection) {
        case 'active':
            return `Ambient — enregistrement (${state.streams || 0} flux)`;
        case 'paused': return 'Ambient — en pause';
        case 'busy': return 'Ambient — transition…';
        case 'error': return 'Ambient — dégradé';
        case 'offline': return 'Ambient — injoignable';
        default: return 'Ambient — état inconnu';
    }
}

class AmbientApi {
    constructor() {
        this.session = new Soup.Session();
        this.token = readToken();
    }

    _request(path, method = 'GET', body = null) {
        return new Promise((resolve, reject) => {
            if (!this.token) {
                reject(new Error('Token Ambient non trouvé'));
                return;
            }
            const message = Soup.Message.new(method, API_URL + path);
            if (!message) {
                reject(new Error('Requête HTTP invalide'));
                return;
            }
            message.get_request_headers().append('Authorization', 'Bearer ' + this.token);
            if (body) {
                message.set_request_body_from_bytes(
                    'application/json',
                    new GLib.Bytes(new TextEncoder().encode(body))
                );
            }
            this.session.send_and_read_async(
                message, GLib.PRIORITY_DEFAULT, null,
                (session, result) => {
                    try {
                        const bytes = session.send_and_read_finish(result);
                        if (message.get_status() !== 200) {
                            reject(new Error(`HTTP ${message.get_status()}`));
                            return;
                        }
                        const data = bytes.get_data();
                        const text = new TextDecoder().decode(data);
                        resolve(JSON.parse(text));
                    } catch (e) {
                        reject(e);
                    }
                }
            );
        });
    }

    getStatus() {
        return this._request('/api/v1/status');
    }

    setRecord(enabled) {
        return this._request('/api/v1/capture/record', 'PUT',
            JSON.stringify({ enabled }));
    }

    setLive(enabled) {
        return this._request('/api/v1/capture/live', 'PUT',
            JSON.stringify({ enabled }));
    }

    openUrl() {
        return `${API_URL}/#${this.token}`;
    }
}

const AmbientMenu = GObject.registerClass(
class AmbientMenu extends PopupMenu.PopupMenu {
    _init(indicator) {
        super._init(indicator);
        this.indicator = indicator;
        this.api = indicator.api;
        this._build();
    }

    _build() {
        this.removeAll();

        this.stateItem = new PopupMenu.PopupMenuItem('…', { reactive: false });
        this.addMenuItem(this.stateItem);
        this.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        this.recordItem = new PopupMenu.PopupMenuItem('Enregistrement');
        this.recordItem.connect('activate', () => this._toggleRecord());
        this.addMenuItem(this.recordItem);

        this.liveItem = new PopupMenu.PopupMenuItem('Transcription en direct');
        this.liveItem.connect('activate', () => this._toggleLive());
        this.addMenuItem(this.liveItem);

        this.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        const openItem = new PopupMenu.PopupMenuItem('Ouvrir Ambient');
        openItem.connect('activate', () => this._openUI());
        this.addMenuItem(openItem);

        const diagItem = new PopupMenu.PopupMenuItem('Diagnostics');
        diagItem.connect('activate', () => this._openDiagnostics());
        this.addMenuItem(diagItem);
    }

    update(state) {
        this.stateItem.label.text = labelForState(state);

        if (state.connection === 'offline' || state.connection === 'unknown') {
            this.recordItem.reactive = false;
            this.liveItem.reactive = false;
            return;
        }

        this.recordItem.reactive = true;
        this.liveItem.reactive = true;
        this.recordItem.label.text = state.record
            ? '■ Suspendre l’enregistrement'
            : '● Reprendre l’enregistrement';
        this.liveItem.label.text = state.live
            ? '✓ Transcription en direct active'
            : '○ Activer la transcription en direct';
    }

    _toggleRecord() {
        const current = this.indicator.lastState?.record ?? false;
        this.api.setRecord(!current)
            .then(() => this.indicator.refresh())
            .catch((e) => log(`Ambient: erreur Record: ${e}`));
    }

    _toggleLive() {
        const current = this.indicator.lastState?.live ?? true;
        this.api.setLive(!current)
            .then(() => this.indicator.refresh())
            .catch((e) => log(`Ambient: erreur Live: ${e}`));
    }

    _openUI() {
        Gio.AppInfo.launch_default_for_uri(this.api.openUrl(), null);
    }

    _openDiagnostics() {
        Gio.AppInfo.launch_default_for_uri(
            this.api.openUrl() + '?panel=diagnostics', null
        );
    }
});

const AmbientIndicator = GObject.registerClass(
class AmbientIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Ambient');
        this.api = new AmbientApi();
        this.lastState = null;
        this._pollId = 0;

        this.icon = new St.Icon({
            icon_name: 'dialog-question-symbolic',
            style_class: 'system-status-icon',
        });
        this.add_child(this.icon);

        this.menu = new AmbientMenu(this);
        this.setMenu(this.menu);
    }

    start() {
        this.refresh();
        this._pollId = GLib.timeout_add(
            GLib.PRIORITY_DEFAULT, POLL_INTERVAL, () => {
                this.refresh();
                return GLib.SOURCE_CONTINUE;
            }
        );
    }

    stop() {
        if (this._pollId) {
            GLib.source_remove(this._pollId);
            this._pollId = 0;
        }
    }

    refresh() {
        this.api.getStatus()
            .then((status) => {
                const state = this._mapState(status);
                this.lastState = state;
                this.icon.icon_name = iconForConnection(state.connection);
                this.menu.update(state);
            })
            .catch(() => {
                this.icon.icon_name = 'network-offline-symbolic';
                this.menu.update({ connection: 'offline' });
            });
    }

    _mapState(status) {
        return {
            connection: status.record ? 'active' : 'paused',
            record: status.record,
            live: status.live,
            streams: status.streams || 0,
        };
    }
});

export default class AmbientExtension extends Extension.Extension {
    enable() {
        this.indicator = new AmbientIndicator();
        Main.panel.addToStatusArea('ambient', this.indicator);
        this.indicator.start();
    }

    disable() {
        if (this.indicator) {
            this.indicator.stop();
            this.indicator.destroy();
            this.indicator = null;
        }
    }
}
