<script setup lang="ts">
import { computed, ref, onMounted } from "vue";
import { basicSetup, EditorView } from "codemirror";
import { keymap } from "@codemirror/view";
import { Transaction } from "@codemirror/state";
import createClient from "openapi-fetch";
import type { paths, components } from "./schema";
import { ambientDecorations, setDecorations } from "./decorations";
const secret = ref(""),
  documents = ref<any[]>([]);
const baseUrl = "/api/v1";
if (location.hash) {
  sessionStorage.token = location.hash.slice(1);
  history.replaceState(null, "", "/");
}
const headers = { Authorization: "Bearer " + sessionStorage.token };
const client = createClient<paths>({ baseUrl: location.origin, headers });
async function request(path: string, method = "GET", body?: any) {
  const r = await fetch(baseUrl + path, {
    method,
    headers: {
      ...headers,
      ...(body instanceof FormData
        ? {}
        : { "Content-Type": "application/json" }),
    },
    body: body instanceof FormData ? body : JSON.stringify(body),
  });
  if (!r.ok) throw Error(String(r.status));
  return r.json();
}
const list = ref<any[]>([]),
  doc = ref<any>(),
  cfg = ref<any>(),
  devices = ref<any>(),
  health = ref<any>(),
  query = ref(""),
  state = ref(""),
  panel = ref(false),
  advanced = ref(false),
  selectedClip = ref(""),
  nav = ref(true),
  host = ref<HTMLElement>(),
  message = ref(""),
  raw = ref<any[]>([]),
  audio = ref(""),
  showDecorations = ref(true);
const clips = computed<any[]>(() => doc.value?.passages ?? []);
const clipIndex = computed(() =>
  Math.max(
    0,
    clips.value.findIndex((p) => p.id === selectedClip.value),
  ),
);
const clip = computed(() => clips.value[clipIndex.value]);
const versions = computed(() =>
  raw.value.filter((j) => j.asset === clip.value?.id),
);
function sourceName(source: string) {
  if (source.endsWith(".monitor")) return "Son système";
  if (source.startsWith("alsa_input.")) return "Microphone";
  return source === "import" ? "Import" : source;
}
let audioRequest = 0;
function releaseAudio() {
  audioRequest++;
  URL.revokeObjectURL(audio.value);
  audio.value = "";
}
function choose(index: number) {
  releaseAudio();
  selectedClip.value = clips.value[index].id;
  message.value = "";
}
let view: EditorView,
  controller: AbortController,
  rev = 0,
  shadow = "",
  busy = false,
  blocked = false,
  timer: number;
type Edit = components["schemas"]["Edit"];
type Flight = {
  request: Edit;
  viewVersion: number;
  sending: boolean;
  ack?: number;
};
let pending: Edit | undefined,
  inFlight: Flight | undefined,
  blockedOp: { edit: Edit; rev: number } | undefined,
  localVersion = 0;
function diff(a: string, b: string): Edit {
  const x = Array.from(a),
    y = Array.from(b);
  let i = 0,
    j = 0;
  while (i < x.length && x[i] === y[i]) i++;
  while (
    j < Math.min(x.length, y.length) - i &&
    x[x.length - j - 1] === y[y.length - j - 1]
  )
    j++;
  return {
    base: rev,
    oid: crypto.randomUUID(),
    pos: i,
    before: x.slice(i, x.length - j).join(""),
    insert: y.slice(i, y.length - j).join(""),
  };
}
function minimalChange(a: string, b: string) {
  const x = Array.from(a),
    y = Array.from(b);
  let i = 0,
    j = 0;
  while (i < x.length && i < y.length && x[i] === y[i]) i++;
  while (
    j < Math.min(x.length, y.length) - i &&
    x[x.length - j - 1] === y[y.length - j - 1]
  )
    j++;
  return {
    from: x.slice(0, i).join("").length,
    to: x.slice(0, x.length - j).join("").length,
    insert: y.slice(i, y.length - j).join(""),
  };
}
function applyText(text: string, e: Edit) {
  const a = Array.from(text);
  if (
    e.pos > a.length ||
    a.slice(e.pos, e.pos + Array.from(e.before).length).join("") !== e.before
  )
    throw Error("conflict");
  const from = a.slice(0, e.pos).join("").length;
  return text.slice(0, from) + e.insert + text.slice(from + e.before.length);
}
function rebasePosition(pos: number, before: string, op: Edit) {
  const end = pos + Array.from(before).length,
    opEnd = op.pos + Array.from(op.before).length;
  if (!before && op.before && op.pos === pos) throw Error("conflict");
  if (opEnd <= pos)
    return pos + Array.from(op.insert).length - Array.from(op.before).length;
  if (op.pos < end) throw Error("conflict");
  return pos;
}
function key() {
  return "draft-" + doc.value.id;
}
function saved() {
  if (inFlight) {
    draft(true);
    return;
  }
  state.value = "Enregistré";
  sessionStorage.removeItem(key());
}
function draft(preserve = false) {
  if (!view) return;
  const text = view.state.doc.toString();
  if (text === shadow) pending = undefined;
  else if (!preserve || !pending) pending = diff(shadow, text);
  sessionStorage.setItem(
    key(),
    JSON.stringify({
      text,
      rev,
      shadow,
      pending,
      version: localVersion,
      flight: inFlight
        ? { request: inFlight.request, viewVersion: inFlight.viewVersion }
        : undefined,
    }),
  );
  if (blocked) state.value = "Conflit · brouillon conservé";
  else if (!navigator.onLine) state.value = "Hors ligne · nouvelle tentative";
  else state.value = "En attente";
  clearTimeout(timer);
  timer = window.setTimeout(save, 300);
}
function conflict(op?: { edit: Edit; rev: number }) {
  if (op) blockedOp = op;
  blocked = true;
  state.value = "Conflit · résolution dans la session";
}
function dispatchTo(text: string) {
  const current = view.state.doc.toString();
  if (current === text) return;
  view.dispatch({
    changes: minimalChange(current, text),
    annotations: [
      Transaction.remote.of(true),
      Transaction.addToHistory.of(false),
    ],
  });
}
function reconnect() {
  if (!doc.value) return;
  controller?.abort();
  controller = new AbortController();
  listen(doc.value.id, controller.signal);
}
function receive(op: any, signal: AbortSignal) {
  const e = JSON.parse(op.payload) as Edit;
  if (op.rev <= rev || signal.aborted) return;
  if (op.rev !== rev + 1) {
    state.value = "Synchronisation…";
    throw Error("gap");
  }
  const flight = inFlight?.request.oid === e.oid ? inFlight : undefined,
    own = flight || pending?.oid === e.oid,
    nextShadow = applyText(shadow, e),
    current = view.state.doc.toString();
  if (own) {
    shadow = nextShadow;
    rev = op.rev;
    if (flight) inFlight = undefined;
    if (flight && localVersion === flight.viewVersion) {
      pending = undefined;
      dispatchTo(shadow);
      saved();
    } else if (current === shadow) {
      pending = undefined;
      saved();
    } else {
      pending = diff(shadow, current);
      draft(true);
    }
    return;
  }
  const local =
    current === shadow ? undefined : (pending ?? diff(shadow, current));
  if (!local) {
    shadow = nextShadow;
    rev = op.rev;
    if (op.origin === "human") inFlight = undefined;
    dispatchTo(shadow);
    saved();
    return;
  }
  try {
    const rebased = {
        ...local,
        base: op.rev,
        pos: rebasePosition(local.pos, local.before, e),
      },
      nextView = applyText(nextShadow, rebased);
    shadow = nextShadow;
    rev = op.rev;
    pending = rebased;
    if (op.origin === "human") inFlight = undefined;
    dispatchTo(nextView);
    draft(true);
  } catch {
    if (op.origin === "human") {
      conflict({ edit: e, rev: op.rev });
      return;
    }
    shadow = nextShadow;
    rev = op.rev;
    inFlight = undefined;
    pending = current === shadow ? undefined : diff(shadow, current);
    if (pending) draft(true);
    else saved();
  }
}
async function save() {
  if (busy || blocked || !view) return;
  let flight = inFlight;
  if (flight?.sending || flight?.ack !== undefined) return;
  if (!flight) {
    const text = view.state.doc.toString();
    if (text === shadow) {
      pending = undefined;
      saved();
      return;
    }
    pending ??= diff(shadow, text);
    flight = {
      request: pending,
      viewVersion: localVersion,
      sending: false,
    };
    inFlight = flight;
  }
  const current = flight;
  current.sending = true;
  busy = true;
  draft(true);
  try {
    const ack = await request(
      "/sessions/" + doc.value.id + "/operations",
      "POST",
      current.request,
    );
    if (inFlight !== current) return;
    current.sending = false;
    current.ack = ack;
    state.value = "Accusé reçu · synchronisation";
    if (ack !== rev + 1) reconnect();
    window.setTimeout(() => {
      if (inFlight === current && !blocked) reconnect();
    }, 450);
  } catch (e) {
    if (inFlight !== current) return;
    current.sending = false;
    if (blocked) return;
    if (String(e).includes("409")) {
      draft(true);
      state.value = "Synchronisation…";
      reconnect();
    } else {
      draft(true);
      state.value = "Hors ligne · nouvelle tentative";
    }
  } finally {
    busy = false;
    if (!blocked && !inFlight && view.state.doc.toString() !== shadow) {
      clearTimeout(timer);
      timer = window.setTimeout(save, 300);
    }
  }
}
async function listen(id: number, signal: AbortSignal) {
  while (!signal.aborted && !blocked) {
    try {
      const r = await fetch(
        baseUrl + "/sessions/" + id + "/events?after=" + rev,
        { headers, signal },
      );
      if (!r.ok) throw Error(String(r.status));
      const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "";
      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += value;
        let end;
        while ((end = buf.indexOf("\n\n")) >= 0) {
          const data = buf
            .slice(0, end)
            .split("\n")
            .find((l) => l.startsWith("data: "));
          buf = buf.slice(end + 2);
          if (!data) continue;
          receive(JSON.parse(data.slice(6)), signal);
          if (blocked || signal.aborted) return;
        }
      }
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 450));
  }
}
async function resolveKeep() {
  if (!view) return;
  if (blockedOp) {
    shadow = applyText(shadow, blockedOp.edit);
    rev = blockedOp.rev;
  } else {
    const current = await request("/sessions/" + doc.value.id);
    shadow = current.body;
    rev = current.rev;
    doc.value = current;
  }
  inFlight = undefined;
  blocked = false;
  blockedOp = undefined;
  pending =
    view.state.doc.toString() === shadow
      ? undefined
      : diff(shadow, view.state.doc.toString());
  if (pending) draft(true);
  else saved();
  reconnect();
}
async function resolveRemote() {
  if (!view) return;
  if (blockedOp) {
    shadow = applyText(shadow, blockedOp.edit);
    rev = blockedOp.rev;
  } else {
    const current = await request("/sessions/" + doc.value.id);
    shadow = current.body;
    rev = current.rev;
    doc.value = current;
  }
  inFlight = undefined;
  blocked = false;
  blockedOp = undefined;
  pending = undefined;
  dispatchTo(shadow);
  saved();
  reconnect();
}
async function refresh() {
  list.value = await request("/sessions?q=" + encodeURIComponent(query.value));
}
async function select(id: number) {
  renaming.value = false; // #115 : annule un renommage en cours au changement
  if (
    view &&
    (busy || pending || blocked || view.state.doc.toString() !== shadow)
  ) {
    message.value = "Sauvegarde en attente";
    return;
  }
  const s = await request("/sessions/" + id);
  if (
    view &&
    (busy || pending || blocked || view.state.doc.toString() !== shadow)
  )
    return;
  controller?.abort();
  view?.destroy();
  controller = new AbortController();
  doc.value = s;
  rev = s.rev;
  shadow = s.body;
  pending = undefined;
  inFlight = undefined;
  blocked = false;
  blockedOp = undefined;
  localVersion = 0;
  raw.value = [];
  documents.value = [];
  message.value = "";
  releaseAudio();
  selectedClip.value = "";
  const local = JSON.parse(sessionStorage.getItem(key()) || "null");
  state.value = "Enregistré";
  view = new EditorView({
    doc: local?.text ?? shadow,
    parent: host.value,
    extensions: [
      keymap.of([
        {
          key: "Ctrl-Space",
          run: () => {
            preview();
            return true;
          },
        },
      ]),
      basicSetup,
      EditorView.lineWrapping,
      ambientDecorations(),
      EditorView.updateListener.of((u) => {
        if (
          u.docChanged &&
          !u.transactions.some((t) => t.annotation(Transaction.remote))
        ) {
          localVersion++;
          draft();
        }
      }),
    ],
  });
  // Applique les decorations initiales depuis l'API
  if (s.decorations && showDecorations.value) {
    setDecorations(view, s.decorations, true);
  }
  if (local && (local.text !== shadow || local.pending || local.flight)) {
    if (local.rev !== rev) conflict();
    else {
      pending = local.pending;
      localVersion = local.version ?? 0;
      if (local.flight)
        inFlight = { ...local.flight, sending: false, ack: undefined };
      draft(true);
    }
  }
  listen(id, controller.signal);
}
async function forkDraft() {
  const id = await request("/sessions", "POST");
  const text = view.state.doc.toString();
  await request("/sessions/" + id + "/operations", "POST", {
    oid: crypto.randomUUID(),
    base: 0,
    pos: 0,
    before: "",
    insert: text,
  });
  if (text !== view.state.doc.toString()) return;
  sessionStorage.removeItem(key());
  pending = undefined;
  inFlight = undefined;
  blockedOp = undefined;
  shadow = text;
  blocked = false;
  await select(id);
  await refresh();
}
async function toggle() {
  const current = await request("/settings");
  if (cfg.value.record) {
    releaseAudio();
  }
  await request("/settings", "PUT", {
    ...current,
    record: cfg.value.record,
    live: cfg.value.live,
  });
  await check();
}
async function add() {
  await select(await request("/sessions", "POST"));
  await refresh();
  view.focus();
}
async function configure() {
  // Quick changes must never enable a hidden provider consent.
  const full = advanced.value;
  const body = full
    ? cfg.value
    : {
        ...(await request("/settings")),
        sources: cfg.value.sources,
        profiles: cfg.value.profiles,
        ...(cfg.value.profiles.includes("nano")
          ? { nano_mode: cfg.value.nano_mode }
          : {}),
        live: cfg.value.live,
      };
  const { error } = await client.PUT("/api/v1/settings", { body });
  if (!error && full && secret.value) {
    await fetch(baseUrl + "/provider-key", {
      method: "POST",
      headers,
      body: secret.value,
    });
    secret.value = "";
  }
  message.value = error ? "Paramètres refusés" : "Paramètres enregistrés";
  await check();
}
async function check() {
  health.value = await request("/status");
}
// #85 : indicateurs synthétiques de l'en-tête. Une métrique absente est
// « indisponible », jamais zéro ou OK. Aucun texte privé n'est affiché.
const statusBadges = computed(() => {
  const h = health.value;
  if (!h) return [{ key: "api", label: "API : indisponible", alert: true }];
  const badges: { key: string; label: string; alert: boolean }[] = [];
  const queue = (h.jobs || [])
    .filter((j: any) => ["pending", "running"].includes(j.state))
    .reduce((s: number, j: any) => s + j.count, 0);
  badges.push({
    key: "queue",
    label: `File STT : ${queue} en cours`,
    alert: queue > 0,
  });
  const lat = h.latency_ms || {};
  const p95 = [lat.first_partial?.p95, lat.tiny_final?.p95].filter(
    (v: any) => typeof v === "number",
  );
  badges.push({
    key: "latency",
    label: p95.length
      ? `Retard STT p95 : ${Math.round(Math.max(...p95))} ms`
      : "Retard STT : indisponible",
    alert: false,
  });
  const pending = h.pending_clips ?? 0;
  const tinyEmpty = h.tiny_empty ?? 0;
  if (pending > 0 || tinyEmpty > 0) {
    badges.push({
      key: "alerts",
      label: `Alertes : ${pending} extraits en attente, ${tinyEmpty} finales Tiny vides`,
      alert: true,
    });
  }
  badges.push({
    key: "storage",
    label: h.mounted ? "Stockage accessible" : "Volume déconnecté",
    alert: !h.mounted,
  });
  return badges;
});
function openDiagnostics() {
  panel.value = true;
  advanced.value = true;
}
// #115 : renommage manuel du titre. Entrée valide, Échap annule, la perte de
// focus valide (règle documentée). La session ciblée est figée au départ pour
// ne jamais renommer la mauvaise session si l'utilisateur change de session.
const renaming = ref(false);
const titleDraft = ref("");
let renamingSid = 0;
function startRename() {
  renamingSid = doc.value.id;
  titleDraft.value = doc.value.title || "";
  renaming.value = true;
}
function cancelRename() {
  renaming.value = false;
}
async function saveTitle() {
  if (!renaming.value) return;
  renaming.value = false;
  const title = titleDraft.value.trim();
  if (!title) {
    message.value = "Titre refusé (vide)";
    return;
  }
  try {
    const r = await request("/sessions/" + renamingSid + "/title", "PUT", {
      title,
    });
    if (doc.value.id === renamingSid) doc.value.title = r.title;
    await refresh();
    message.value = "Titre renommé";
  } catch {
    message.value = "Titre refusé (vide ou trop long)";
  }
}
function toggleDecorations() {
  if (view && doc.value?.decorations) {
    setDecorations(view, doc.value.decorations, showDecorations.value);
  }
}
async function upload(e: Event) {
  for (const f of (e.target as HTMLInputElement).files!) {
    const body = new FormData();
    body.append("file", f);
    try {
      await select(await request("/import", "POST", body));
      await refresh();
    } catch {
      message.value = "Import impossible";
    }
  }
}
const jobLabels: Record<string, string> = {
  pending: "En attente",
  running: "En cours",
  completed: "Terminé",
  cancelling: "Annulation en cours",
  cancelled: "Annulé",
  failed: "Échec",
};
async function controlJob(jid: number, action: "cancel" | "retry") {
  const { error } = await client.POST("/api/v1/jobs/{jid}/{action}", {
    params: { path: { jid, action } },
  });
  if (error)
    message.value = "État du travail modifié. Vérifiez la nouvelle liste.";
  await details();
}
async function details() {
  const id = doc.value.id;
  const path = "/sessions/" + id;
  const [docs, versions, current] = await Promise.all([
    request(path + "/documents"),
    request(path + "/raw"),
    request(path),
  ]);
  if (id !== doc.value.id) return;
  documents.value = docs;
  raw.value = versions;
  doc.value = current;
}
async function preview() {
  if (!view || blocked) return;
  await save();
  if (busy || pending || blocked) return;
  const id = doc.value.id;
  const data = await request("/sessions/" + id);
  if (
    id !== doc.value.id ||
    data.rev !== rev ||
    shadow !== view.state.doc.toString()
  )
    return;
  const pos = Array.from(
    shadow.slice(0, view.state.selection.main.from),
  ).length;
  const hit = data.passages.find(
    (a: any) => a.range && a.range[0] <= pos && pos < a.range[1],
  );
  if (!hit) {
    message.value = "Aucun passage audio associé";
    return;
  }
  doc.value = data;
  message.value = "Position approximative · extrait complet";
  await play(hit.id);
}
async function play(id: string) {
  releaseAudio();
  selectedClip.value = id;
  const ticket = audioRequest;
  const r = await fetch(baseUrl + "/audio/" + id, { headers });
  if (ticket !== audioRequest) return;
  if (!r.ok) {
    message.value =
      r.status === 409
        ? "Suspendez la capture avant l’écoute"
        : "Audio indisponible";
    return;
  }
  const blob = await r.blob();
  if (ticket === audioRequest && !cfg.value.record)
    audio.value = URL.createObjectURL(blob);
}
function end() {
  view.dispatch({
    selection: { anchor: view.state.doc.length },
    scrollIntoView: true,
  });
  view.focus();
}
onMounted(async () => {
  try {
    cfg.value = (await client.GET("/api/v1/settings")).data;
    request("/devices").then((d) => (devices.value = d));
    await refresh();
    if (list.value.length) await select(list.value[0].id);
    await check();
    setInterval(() => {
      if (panel.value)
        request("/devices")
          .then((d) => (devices.value = d))
          .catch(() => {});
      refresh().then(() => {
        if (!doc.value && list.value[0]?.active) select(list.value[0].id);
      });
      if (
        raw.value.some((j) =>
          ["pending", "running", "cancelling"].includes(j.state),
        )
      ) {
        const id = doc.value.id;
        request("/sessions/" + id + "/raw")
          .then((rows) => {
            if (doc.value.id === id) raw.value = rows;
          })
          .catch(() => {});
      }
      check().catch(() => (health.value = null));
    }, 4000);
  } catch {
    message.value = "Connexion impossible · lancez ambient open";
  }
});
</script>
<template>
  <header>
    <button @click="nav = !nav" aria-label="Basculer la liste des sessions">
      ☰</button
    ><strong>∿ Ambient</strong>
    <template v-if="cfg"
      ><button
        :class="{ red: cfg.record }"
        :aria-label="
          cfg.record
            ? 'Suspendre l’enregistrement'
            : 'Démarrer l’enregistrement'
        "
        @click="
          cfg.record = !cfg.record;
          toggle();
        "
      >
        {{ cfg.record ? "■ Suspendre" : "● Enregistrer" }}
      </button>
      <label
        ><input
          type="checkbox"
          v-model="cfg.live"
          @change="toggle"
        />Transcription</label
      >
      <span aria-live="polite">{{
        health ? health.streams + " flux actifs" : "Déconnecté"
      }}</span>
      <button
        v-for="b in statusBadges"
        :key="b.key"
        class="badge"
        :class="{ alert: b.alert }"
        :aria-label="b.label + ' — ouvrir le diagnostic détaillé'"
        @click="openDiagnostics"
      >
        {{ b.label }}
      </button>
      <label
        ><input
          type="checkbox"
          v-model="showDecorations"
          @change="toggleDecorations"
        />Couleurs</label
      >
      <button
        @click="
          panel = !panel;
          advanced = false;
        "
        :aria-expanded="panel"
        aria-label="Basculer les réglages"
      >
        Réglages
      </button></template
    >
  </header>
  <div role="status" aria-live="polite" aria-atomic="true">{{ message }}</div>
  <main>
    <aside v-show="nav">
      <button class="primary" @click="add">＋ Nouvelle session</button>
      <label class="file"
        >Importer un audio<input
          type="file"
          accept="audio/*"
          multiple
          @change="upload"
      /></label>
      <input
        type="search"
        placeholder="Rechercher…"
        aria-label="Rechercher dans les sessions"
        v-model="query"
        @input="refresh"
      />
      <button
        v-for="s in list"
        :key="s.id"
        @click="select(s.id)"
        :class="{ active: s.id === doc?.id }"
      >
        {{ s.pin ? "★ " : "" }}{{ s.title }} · {{ s.id
        }}<small>{{ new Date(s.created * 1000).toLocaleString("fr") }}</small>
      </button>
    </aside>
    <section>
      <div v-if="doc" class="bar">
        <button
          :aria-label="
            doc.pin ? 'Désépingler la session' : 'Épingler la session'
          "
          @click="
            request(
              '/sessions/' + doc.id + '/pin?value=' + !doc.pin,
              'PUT',
            ).then((v) => (doc.pin = v))
          "
        >
          {{ doc.pin ? "★ Épinglée" : "☆ Épingler" }}
        </button>
        <input
          v-if="renaming"
          v-model="titleDraft"
          class="title-input"
          aria-label="Titre de la session"
          @keydown.enter="saveTitle"
          @keydown.esc="cancelRename"
          @blur="saveTitle"
        />
        <button
          v-else
          @click="startRename"
          aria-label="Renommer la session"
          :title="doc.title"
        >
          {{ doc.title }} ✎
        </button>
        <span aria-live="polite">{{ state }}</span><template v-if="blocked"
          ><button @click="resolveKeep">Garder ma correction</button
          ><button @click="resolveRemote">Utiliser le texte distant</button
          ><button @click="forkDraft">Sauver dans une copie</button></template
        ><button @click="details" aria-label="Afficher l’audio et les versions">
          Audio et versions</button
        ><button
          title="Extrait approximatif · Ctrl+Espace"
          aria-label="Écouter un extrait audio"
          @click="preview"
        >
          Écouter</button
        ><button
          @click="end"
          aria-label="Marquer la fin de la transcription en direct"
        >
          Fin ↓
        </button>
      </div>
      <p v-else>
        Créez une session ou sélectionnez une source dans les réglages.
      </p>
      <div ref="host" class="editor"></div>
      <div
        class="versions"
        v-if="
          documents.length ||
          raw.length ||
          doc?.passages.length ||
          doc?.speakers.length
        "
      >
        <button
          v-for="(value, alias) in doc.profiles"
          :disabled="!!value"
          :aria-label="
            value
              ? `Locuteur ${alias} confirmé`
              : `Confirmer le locuteur ${alias}`
          "
          @click="
            request(
              '/sessions/' +
                doc.id +
                '/speakers?alias=' +
                encodeURIComponent(String(alias)),
              'POST',
            ).then(details)
          "
        >
          {{ value ? "✓" : "Confirmer" }} @{{ alias }}
        </button>
        <div
          v-if="clip"
          class="player"
          role="group"
          aria-label="Écoute des extraits"
        >
          <button
            :disabled="clipIndex === 0"
            aria-label="Extrait précédent"
            @click="choose(clipIndex - 1)"
          >
            ←
          </button>
          <span aria-live="polite" :title="clip.source"
            >Extrait {{ clipIndex + 1 }} / {{ clips.length }} ·
            {{ sourceName(clip.source) }} ·
            {{ (clip.ms / 1000).toLocaleString("fr") }} s</span
          >
          <button
            :disabled="clipIndex === clips.length - 1"
            aria-label="Extrait suivant"
            @click="choose(clipIndex + 1)"
          >
            →
          </button>
          <audio
            v-if="audio"
            controls
            autoplay
            :src="audio"
            aria-label="Lecteur audio de l’extrait"
          ></audio>
          <button
            v-else
            :disabled="clip.purged || cfg.record"
            @click="play(clip.id)"
          >
            {{
              clip.purged
                ? "Purgé"
                : cfg.record
                  ? "Suspendre pour écouter"
                  : "▶ Lire l’extrait"
            }}
          </button>
          <button
            v-if="cfg.allow_stt && !clip.purged"
            @click="request('/sessions/' + doc.id + '/stt/' + clip.id, 'POST')"
          >
            Envoyer cet extrait à {{ cfg.provider }}
          </button>
        </div>
        <p v-for="d in documents">
          {{ d.kind }} · v{{ d.rev }} · {{ d.value }}
        </p>
        <p v-for="j in versions" :key="j.id">
          #{{ j.id }} · {{ j.profile }} · {{ jobLabels[j.state] }}
          {{
            j.state === "completed" && !j.result?.trim()
              ? "Aucun texte final"
              : j.result
          }}
          <button
            v-if="['running', 'pending'].includes(j.state)"
            :aria-label="`Annuler le job ${j.id}`"
            @click="controlJob(j.id, 'cancel')"
          >
            Annuler
          </button>
          <button
            v-if="['failed', 'cancelled'].includes(j.state)"
            :aria-label="`Relancer le job ${j.id}`"
            @click="controlJob(j.id, 'retry')"
          >
            Relancer
          </button>
        </p>
      </div>
    </section>
    <aside v-if="panel && devices" class="settings" aria-label="Réglages">
      <button
        :aria-expanded="advanced"
        aria-controls="advanced-options"
        @click="advanced = !advanced"
      >
        {{ advanced ? "← Réglages rapides" : "Paramètres avancés" }}
      </button>
      <div v-show="!advanced" class="options">
        <label
          ><input
            type="checkbox"
            v-model="cfg.live"
            @change="toggle"
          />Transcription en direct</label
        >
        <h3>Sources</h3>
        <label v-for="s in devices.sources"
          ><input type="checkbox" v-model="cfg.sources" :value="s" />{{
            s
          }}</label
        >
        <p v-if="!devices.sources.length">Aucune source PipeWire</p>
        <h3>Modèles CPU</h3>
        <label v-for="p in ['tiny', 'nano', '2b']"
          ><input type="checkbox" v-model="cfg.profiles" :value="p" />{{
            p === "nano" ? "Cohere Nano" : p
          }}
          · {{ health?.models[p] ? "détecté" : "indisponible" }}</label
        >
        <template v-if="cfg.profiles.includes('nano')">
          <label
            >Transcription Nano
            <select v-model="cfg.nano_mode">
              <option value="verbatim">Mot à mot</option>
              <option value="clean">Nettoyée</option>
            </select>
          </label>
          <small
            >Le mode nettoyé réduit les hésitations et les répétitions. Nano
            traite les extraits sur secteur.</small
          >
        </template>
      </div>
      <div id="advanced-options" class="options" v-show="advanced">
        <h3>Diagnostic</h3>
        <template v-if="health">
          <div v-if="health.latency_ms">
            <b>Latence moteur hors affichage</b>
            <p
              v-for="(label, key) in {
                first_partial: 'Premier texte',
                tiny_final: 'Texte final',
              }"
              :key="key"
            >
              {{ label }} · {{ health.latency_ms[key].count }} mesures
              <template v-if="health.latency_ms[key].count"
                ><br />Dernière {{ health.latency_ms[key].last }} ms · p95
                {{ health.latency_ms[key].p95 }} ms</template
              >
            </p>
          </div>
          <p>
            {{ health.streams }} flux actifs ·
            {{ health.pending_clips }} extraits à récupérer
          </p>
          <p>Tiny sans texte final · {{ health.tiny_empty ?? "—" }}</p>
          <p>
            {{ health.mounted ? "Stockage accessible" : "Volume déconnecté" }} ·
            {{ health.space ? "Espace disponible" : "Espace insuffisant" }}
          </p>
          <details>
            <summary>Diagnostic technique</summary>
            <pre>{{ JSON.stringify(health, null, 2) }}</pre>
          </details>
        </template>
        <p v-else>Service indisponible</p>
        <h3>Performances</h3>
        <label
          >Threads
          <input type="number" v-model.number="cfg.threads" min="1" max="6"
        /></label>
        <label
          >Inactivité GNOME avant Nano et 2B (secondes)
          <input
            type="number"
            min="0"
            max="3600"
            v-model.number="cfg.idle_seconds"
        /></label>
        <small
          >0 désactive le contrôle d’inactivité. La protection sur batterie
          reste active.</small
        >
        <p v-if="health?.heavy_admission === 'IDLE_UNAVAILABLE'">
          Compteur GNOME indisponible. Traitements lourds en attente.
        </p>
        <h3>Archives</h3>
        <label
          >Volume de stockage
          <select v-model="cfg.volume" aria-label="Volume de stockage">
            <option value="">Disque local</option>
            <option v-for="v in devices.volumes">{{ v }}</option>
          </select>
        </label>
        <label
          >Jours <input type="number" v-model.number="cfg.days" min="1"
        /></label>
        <h3>Fournisseur facultatif</h3>
        <label
          >URL du provider
          <input
            placeholder="URL HTTPS"
            aria-label="URL du provider"
            v-model="cfg.provider"
            @input="cfg.allow_summary = cfg.allow_stt = false"
          />
        </label>
        <label
          >Modèle de résumé
          <input
            placeholder="Modèle de résumé"
            aria-label="Modèle de résumé"
            v-model="cfg.summary_model"
          />
        </label>
        <label
          ><input type="checkbox" v-model="cfg.allow_summary" />Envoyer
          automatiquement les textes des sessions closes, historique compris,
          pour résumé</label
        >
        <label
          >Modèle audio
          <input
            placeholder="Modèle audio"
            aria-label="Modèle audio STT"
            v-model="cfg.stt_model"
          />
        </label>
        <label
          ><input type="checkbox" v-model="cfg.allow_stt" />Autoriser l’envoi
          manuel de pistes audio</label
        >
        <label
          >Clé du provider
          <input
            type="password"
            placeholder="Clé du fournisseur"
            aria-label="Clé du provider"
            v-model="secret"
          />
        </label>
      </div>
      <button class="primary" @click="configure">Appliquer</button>
    </aside>
  </main>
</template>
<style>
:root {
  font: 15px system-ui;
  color-scheme: light dark;
  --paper: light-dark(#fff, #192626);
  --ink: light-dark(#153b37, #dbefec);
  --bg: light-dark(#f3f6f5, #122020);
  --line: light-dark(#dce5e2, #324644);
  --ambient-annotation-bg: light-dark(#fff3cd, #3d3520);
  --ambient-annotation-border: #ffc107;
  --ambient-tag-color: light-dark(#008080, #20c997);
  --ambient-speaker-color: light-dark(#6a5acd, #b19cd9);
  --ambient-human-bg: light-dark(#d4edda, #1e4620);
  --ambient-partial-bg: light-dark(#d1ecf1, #1a3a4a);
  --ambient-consolidated-color: light-dark(#6c757d, #adb5bd);
  --ambient-upgrade-bg: light-dark(#e2e3e5, #343a40);
  --ambient-md-color: light-dark(#6f42c1, #b19cd9);
  --ambient-code-bg: light-dark(#f8f9fa, #2d3748);
  color: var(--ink);
  background: var(--bg);
}
body {
  margin: 0;
}
header,
.bar {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--line);
  background: var(--paper);
}
strong {
  font-size: 22px;
  letter-spacing: -1px;
  margin-right: auto;
}
button,
input,
select,
.file {
  font: inherit;
  color: inherit;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--paper);
  padding: 9px;
  cursor: pointer;
  max-width: 100%;
  box-sizing: border-box;
}
button:hover,
.active {
  border-color: #168372;
}
summary:focus-visible,
button:focus-visible,
input:focus-visible,
select:focus-visible,
.file:focus-within {
  outline: 2px solid #168372;
  outline-offset: 2px;
}
.active {
  box-shadow: inset 4px 0 #168372;
}
.primary {
  background: #09695e;
  color: white;
}
.red {
  background: #aa2837;
  color: white;
}
.badge {
  font-size: 13px;
  padding: 4px 8px;
  border-radius: 12px;
}
.badge.alert {
  border-color: #aa2837;
  color: #aa2837;
  font-weight: 600;
}
.title-input {
  max-width: 240px;
  padding: 4px 8px;
}
main {
  display: flex;
  height: calc(100dvh - 100px);
}
aside {
  width: 218px;
  padding: 16px;
  overflow: auto;
  flex-shrink: 0;
}
aside > *,
.options > * {
  display: block;
  width: 100%;
  margin-bottom: 10px;
  text-align: left;
  overflow-wrap: anywhere;
}
small {
  display: block;
  opacity: 0.7;
  margin-top: 5px;
}
.file input {
  width: 100%;
  padding: 0;
  border: 0;
  margin-top: 6px;
}
section {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--paper);
}
.bar span {
  margin-right: auto;
}
.editor {
  flex: 1;
  min-height: 0;
}
.cm-editor {
  height: 100%;
  font-size: 17px;
}
.cm-editor .cm-content {
  padding: 24px;
  line-height: 1.75;
  caret-color: var(--ink);
}
.cm-editor .cm-scroller {
  font-family: system-ui;
  overflow: auto;
}
.cm-editor .cm-gutters {
  background: var(--bg);
  color: var(--ink);
}
.settings {
  width: 264px;
}
.bar {
  flex-wrap: wrap;
  gap: 8px;
}
.settings p {
  padding: 0;
}
.settings summary {
  cursor: pointer;
}
.player {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 6px;
  border-top: 1px solid var(--line);
}
.player span {
  overflow-wrap: anywhere;
}
.player audio {
  flex: 1;
  min-width: 205px;
  max-width: 100%;
  height: 38px;
}
.player button:disabled {
  cursor: default;
  opacity: 0.65;
}
.versions {
  overflow: auto;
  max-height: 160px;
  padding: 8px;
}
p,
[role="status"] {
  padding: 4px 18px;
}
[role="status"] {
  min-height: 20px;
}
pre {
  white-space: pre-wrap;
}
</style>
