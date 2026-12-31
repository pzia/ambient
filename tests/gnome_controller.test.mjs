// Exercice du contrôleur de production avec une API synthétique, sans session GNOME.
import assert from 'node:assert/strict';
import test from 'node:test';
import {Controller} from '../gnome-extension/ambient-applet@ambient/controller.js';

function setup() {
    const backend = {record: false, live: true, streams: 0, private: 'FAKE_PRIVATE_DATA'};
    const calls = [];
    const views = [];
    const api = {
        async getStatus() {
            calls.push('status');
            return {...backend};
        },
        async setCapture(key, enabled) {
            calls.push([key, enabled]);
            backend[key] = enabled;
            return enabled;
        },
        close() { calls.push('close'); },
    };
    const controller = new Controller(api, view => views.push(view));
    return {controller, api, backend, calls, views, view: () => views.at(-1)};
}

test('quatre combinaisons Record/Live, confirmation et préférence indépendante', async () => {
    for (const record of [true, false]) {
        for (const live of [true, false]) {
            for (const key of ['record', 'live']) {
                const {backend, controller, view, calls} = setup();
                Object.assign(backend, {record, live});
                await controller.refresh();
                const before = {record, live};
                await controller.toggle(key);
                assert.deepEqual(calls, ['status', [key, !before[key]], 'status']);
                assert.deepEqual({record: view().record, live: view().live},
                    {...before, [key]: !before[key]});
            }
        }
    }
});

test('changements externes et distinction entre demande et flux observés', async () => {
    const {controller, view, backend, views} = setup();
    assert.equal(view().record, undefined);
    await controller.refresh();
    assert.equal(view().icon, 'media-playback-pause-symbolic');
    backend.record = true;
    await controller.refresh();
    assert.equal(view().icon, 'dialog-warning-symbolic');
    backend.streams = 2;
    await controller.refresh();
    assert.equal(view().icon, 'media-record-symbolic');
    backend.record = false;
    await controller.refresh();
    assert.equal(view().icon, 'system-run-symbolic');
    assert.doesNotMatch(JSON.stringify(views), /FAKE_PRIVATE_DATA/);
});

test('perte ou blocage partiel d’une source (#175) : alerte sans nom de source', async () => {
    const {controller, view, backend, views} = setup();
    Object.assign(backend, {record: true, streams: 2, capture_assessment: 'capture_ok'});
    await controller.refresh();
    assert.equal(view().icon, 'media-record-symbolic');
    backend.capture_assessment = 'capture_source_lost';
    await controller.refresh();
    assert.equal(view().icon, 'dialog-warning-symbolic');
    assert.match(view().title, /source audio perdue/);
    backend.capture_assessment = 'capture_source_blocked';
    await controller.refresh();
    assert.equal(view().icon, 'dialog-warning-symbolic');
    assert.match(view().title, /source audio muette/);
    backend.capture_assessment = 'capture_ok';
    await controller.refresh();
    assert.equal(view().icon, 'media-record-symbolic');
    // Les noms de sources ne fuient jamais dans les vues rendues.
    backend.sources = ['alsa_input.pci-0000_00_1f.3.analog-stereo'];
    backend.capture_assessment = 'capture_source_lost';
    await controller.refresh();
    assert.doesNotMatch(JSON.stringify(views), /alsa_input/);
});

test('hors ligne, statut invalide et reconnexion sans commande implicite', async () => {
    const {controller, view, backend, api, calls} = setup();
    Object.assign(backend, {record: true, streams: 1});
    await controller.refresh();
    for (const result of [null, {...backend, streams: -1}, {...backend, record: 'false'}]) {
        api.getStatus = async () => result;
        await controller.refresh();
        assert.equal(view().record, undefined);
        assert.equal(view().live, undefined);
    }
    api.getStatus = async () => { throw new Error('FAKE_PRIVATE_DATA'); };
    await controller.refresh();
    await controller.toggle('live');
    assert.equal(view().icon, 'network-offline-symbolic');
    assert.doesNotMatch(view().title, /FAKE_PRIVATE_DATA/);
    api.getStatus = async () => backend;
    await controller.refresh();
    assert.equal(view().icon, 'media-record-symbolic');
    assert.deepEqual(calls, ['status']);
});

test('refus, timeout et confirmation incohérente ne signalent aucun succès', async () => {
    for (const put of [
        async () => { throw new Error('FAKE_PRIVATE_DATA'); },
        async () => false,
        async () => true, // Le GET suivant contredit cet acquittement.
    ]) {
        const {controller, api, view} = setup();
        await controller.refresh();
        api.setCapture = put;
        await controller.toggle('record');
        assert.equal(view().title, 'Commande non confirmée');
        assert.equal(view().record, undefined);
        await controller.refresh();
        assert.equal(view().record, false);
    }
});

test('lecture en vol, double clic et poll périodique ne doublent aucune commande', async () => {
    const {controller, api, view, calls, backend} = setup();
    await controller.refresh();
    const pending = Promise.withResolvers();
    const getStatus = api.getStatus;
    api.getStatus = () => pending.promise;
    const poll = controller.refresh();
    const action = controller.toggle('record');
    assert.equal(view().record, undefined);
    await controller.toggle('record');
    await controller.refresh();
    api.getStatus = getStatus;
    pending.resolve({...backend});
    await Promise.all([poll, action]);
    assert.deepEqual(calls, ['status', ['record', true], 'status']);
    assert.equal(view().record, true);
});

test('désactivation en cours de requête sans rendu tardif ni reprise', async () => {
    const {controller, api, views, backend, calls} = setup();
    await controller.refresh();
    const pending = Promise.withResolvers();
    api.getStatus = () => pending.promise;
    const poll = controller.refresh();
    const action = controller.toggle('record');
    controller.close();
    const count = views.length;
    pending.resolve({...backend});
    await Promise.all([poll, action]);
    await controller.refresh();
    assert.equal(views.length, count);
    assert.deepEqual(calls, ['status', 'close']);
});
