// REST local uniquement. Aucune opération bloquante dans le processus Shell.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';

const API = 'http://127.0.0.1:8765/api/v1';
const TIMEOUT_MS = 4000;

function readToken(cancellable) {
    const path = GLib.build_filenamev([GLib.get_user_data_dir(), 'ambient', 'hot', 'token']);
    return new Promise((resolve, reject) => {
        Gio.File.new_for_path(path).load_contents_async(cancellable, (file, result) => {
            try {
                const [, bytes] = file.load_contents_finish(result);
                const token = new TextDecoder().decode(bytes);
                if (!/^[0-9a-f]{64}$/.test(token))
                    throw new Error('Token invalide');
                resolve(token);
            } catch {
                reject(new Error('Accès local indisponible'));
            }
        });
    });
}

export class AmbientApi {
    constructor() {
        this._session = new Soup.Session();
        this._session.set_proxy_resolver(null);
        this._pending = null;
    }

    getStatus() {
        return this._request('/status');
    }

    setCapture(key, enabled) {
        if (!['record', 'live'].includes(key) || typeof enabled !== 'boolean')
            throw new Error('Commande inconnue');
        return this._request(`/capture/${key}`, enabled);
    }

    async _request(path, enabled) {
        if (!this._session || this._pending)
            throw new Error('Client indisponible');
        const cancellable = new Gio.Cancellable();
        this._pending = cancellable;
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, TIMEOUT_MS, () => {
            this._timer = 0;
            cancellable.cancel();
            return GLib.SOURCE_REMOVE;
        });
        try {
            const token = await readToken(cancellable);
            const message = Soup.Message.new(enabled === undefined ? 'GET' : 'PUT', API + path);
            message.add_flags(Soup.MessageFlags.NO_REDIRECT);
            message.get_request_headers().append('Authorization', 'Bearer ' + token);
            if (enabled !== undefined) {
                const bytes = new TextEncoder().encode(JSON.stringify({enabled}));
                message.set_request_body_from_bytes('application/json', new GLib.Bytes(bytes));
            }
            return await new Promise((resolve, reject) => {
                this._session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, cancellable,
                    (session, result) => {
                        try {
                            const bytes = session.send_and_read_finish(result);
                            if (message.get_status() !== 200)
                                throw new Error('Réponse refusée');
                            resolve(JSON.parse(new TextDecoder().decode(bytes.get_data())));
                        } catch (error) {
                            reject(error);
                        }
                    });
            });
        } finally {
            if (this._timer)
                GLib.Source.remove(this._timer);
            this._timer = 0;
            this._pending = null;
        }
    }

    close() {
        if (this._timer)
            GLib.Source.remove(this._timer);
        this._timer = 0;
        this._pending?.cancel();
        this._session?.abort();
        this._session = null;
    }
}
