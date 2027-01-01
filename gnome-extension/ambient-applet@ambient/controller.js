// Ce module ne conserve que les valeurs confirmées nécessaires au menu.
function captureState({record, live, streams, capture_assessment}) {
    if (typeof record !== 'boolean' || typeof live !== 'boolean' ||
        !Number.isSafeInteger(streams) || streams < 0)
        throw new Error('État invalide');

    if (!record && streams > 0)
        return {record, live, icon: 'system-run-symbolic', title: 'Arrêt de la capture en cours…'};
    if (!record)
        return {record, live, icon: 'media-playback-pause-symbolic', title: 'Enregistrement en pause'};
    if (!streams)
        return {record, live, icon: 'dialog-warning-symbolic', title: 'Capture demandée, aucun flux'};
    // #175 : une source se perd ou devient muette pendant que les autres
    // capturent. Titre générique — jamais de nom de source (donnée privée).
    if (capture_assessment === 'capture_source_lost')
        return {record, live, icon: 'dialog-warning-symbolic', title: 'Enregistrement · source audio perdue'};
    if (capture_assessment === 'capture_source_blocked')
        return {record, live, icon: 'dialog-warning-symbolic', title: 'Enregistrement · source audio muette'};
    return {record, live, icon: 'media-record-symbolic', title: `Enregistrement · ${streams} flux`};
}

export class Controller {
    constructor(api, render) {
        this._api = api;
        this._render = render;
        this._status = null;
        this._poll = null;
        this._busy = false;
        render({icon: 'system-run-symbolic', title: 'Connexion…'});
    }

    async refresh() {
        if (!this._api || this._poll || this._busy)
            return;

        this._poll = this._api.getStatus().then(captureState);
        try {
            const status = await this._poll;
            if (this._api && !this._busy) {
                this._status = status;
                this._render(status);
            }
        } catch {
            if (this._api && !this._busy) {
                this._status = null;
                this._render({icon: 'network-offline-symbolic', title: 'État indisponible'});
            }
        } finally {
            this._poll = null;
        }
    }

    async toggle(key) {
        if (!this._api || !this._status || this._busy)
            return;

        // L'action correspond au libellé sur lequel l'utilisateur vient de cliquer.
        // Une lecture déjà en vol ne doit ni la modifier ni en écraser le résultat.
        const enabled = !this._status[key];
        this._busy = true;
        this._status = null;
        this._render({icon: 'system-run-symbolic', title: 'Commande en cours…'});
        try {
            if (this._poll)
                await this._poll;
            if (!this._api || await this._api.setCapture(key, enabled) !== enabled)
                throw new Error('Commande refusée');
            if (!this._api)
                return;
            const status = captureState(await this._api.getStatus());
            if (status[key] !== enabled)
                throw new Error('État non confirmé');
            if (this._api) {
                this._status = status;
                this._render(status);
            }
        } catch {
            if (this._api)
                this._render({icon: 'dialog-warning-symbolic', title: 'Commande non confirmée'});
        } finally {
            this._busy = false;
        }
    }

    close() {
        this._api?.close();
        this._api = null;
        this._render = null;
    }
}
