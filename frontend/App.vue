<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted, nextTick } from "vue";
import { basicSetup, EditorView } from "codemirror";
import { keymap } from "@codemirror/view";
import { Transaction } from "@codemirror/state";
import createClient from "openapi-fetch";
import type { paths, components } from "./schema";
import {
  ambientDecorations,
  setDecorations,
  legendEntries,
} from "./decorations";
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
  showDecorations = ref(true),
  speakerAssignments = ref<any[]>([]),
  speakerConflicts = ref<any[]>([]),
  // #93 phase 2 : catalogue des modèles (installation explicite, activation).
  modelsCatalog = ref<any[]>([]),
  modelsError = ref(""),
  installing = ref(""),
  // #180 phase 3 : états du pipeline de la session courante.
  pipelineSteps = ref<any[]>([]),
  pipelineOpen = ref(false);
const apiConnected = ref(false),
  sseConnected = ref(false),
  diagnosticsOpen = ref(false),
  diagnosticSection = ref(""),
  legendOpen = ref(false);
let diagnosticTrigger: HTMLElement | undefined;
let legendTrigger: HTMLElement | undefined;
let recordLivePending = false; // #193 : action locale Record/Live en cours
let lastDecorationsJson = ""; // #198 : decorations dernières appliquées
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
  sseConnected.value = false;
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
      if (!signal.aborted) sseConnected.value = true;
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
          if (blocked || signal.aborted) {
            if (blocked && !signal.aborted) sseConnected.value = false;
            return;
          }
        }
      }
    } catch {}
    if (!signal.aborted) sseConnected.value = false;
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
  if (
    view &&
    (busy || pending || blocked || view.state.doc.toString() !== shadow)
  ) {
    message.value = "Sauvegarde en attente";
    return;
  }
  const s = await request("/sessions/" + id);
  titleSuggestion.value = null; // #187 : la proposition appartient à la session
  if (
    view &&
    (busy || pending || blocked || view.state.doc.toString() !== shadow)
  )
    return;
  controller?.abort();
  sseConnected.value = false;
  view?.destroy();
  controller = new AbortController();
  doc.value = s;
  titleDraft.value = s.title || ""; // #197 : brouillon du titre synchronisé
  await loadPipeline(); // #180 phase 3 : états du pipeline de la session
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
  lastDecorationsJson = JSON.stringify(s.decorations ?? []); // #198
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
  // #193 : marque une action locale Record/Live en cours pour que le
  // polling ne l'écrase pas avec une réponse plus ancienne.
  recordLivePending = true;
  try {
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
  } finally {
    recordLivePending = false;
  }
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
        tiny_glossary: cfg.value.tiny_glossary,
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
  try {
    health.value = await request("/status");
    apiConnected.value = true;
    // #193 : synchronise les contrôles Record/Live avec l'état confirmé par
    // le backend (actions GNOME, CLI ou autre UI), sans écraser une action
    // locale en cours. Délai de convergence borné par le polling (4 s).
    if (cfg.value && !recordLivePending) {
      const current = await request("/settings");
      cfg.value.record = current.record;
      cfg.value.live = current.live;
    }
  } catch (e) {
    health.value = null;
    apiConnected.value = false;
    throw e;
  }
}
// #93 phase 2 : catalogue des modèles. Installation sur action explicite
// (bouton « Installer »), activation dans les profils actifs. Les erreurs
// sont actionnables et affichées dans la section.
async function loadModels() {
  try {
    const { data, error } = await client.GET("/api/v1/models");
    modelsCatalog.value = error ? [] : (data ?? []);
  } catch {
    modelsCatalog.value = [];
  }
}
async function installModel(profile: string) {
  installing.value = profile;
  modelsError.value = "";
  try {
    const r = await request("/models/" + profile + "/install", "POST");
    message.value = r.message;
  } catch {
    modelsError.value =
      "Installation refusée — réessayez ou vérifiez la connexion";
  } finally {
    installing.value = "";
    await loadModels();
  }
}
// #94 phase 1 : glossaire local (réglages). CRUD tracé et réversible ;
// aucune modification automatique du document canonique, aucun envoi distant.
const glossaryEntries = ref<any[]>([]);
const newGlossaryTerm = ref("");
const newGlossaryReplacement = ref("");
const editingGlossaryId = ref<number | null>(null);
const editGlossaryTerm = ref("");
const editGlossaryReplacement = ref("");
const glossaryError = ref("");
async function loadGlossary() {
  try {
    const r: any = await request("/glossary");
    glossaryEntries.value = r.entries ?? [];
  } catch {
    glossaryEntries.value = [];
  }
}
async function addGlossaryEntry() {
  glossaryError.value = "";
  try {
    await request("/glossary", "POST", {
      term: newGlossaryTerm.value,
      replacement: newGlossaryReplacement.value,
    });
    newGlossaryTerm.value = "";
    newGlossaryReplacement.value = "";
    await loadGlossary();
    message.value = "Terme ajouté au glossaire";
  } catch {
    glossaryError.value = "Terme refusé (vide ou trop long)";
  }
}
function startGlossaryEdit(e: any) {
  editingGlossaryId.value = e.id;
  editGlossaryTerm.value = e.term;
  editGlossaryReplacement.value = e.replacement;
}
async function saveGlossaryEdit(id: number) {
  glossaryError.value = "";
  try {
    await request("/glossary/" + id, "PUT", {
      term: editGlossaryTerm.value,
      replacement: editGlossaryReplacement.value,
    });
    editingGlossaryId.value = null;
    await loadGlossary();
    message.value = "Entrée du glossaire modifiée";
  } catch {
    glossaryError.value = "Modification refusée";
  }
}
async function removeGlossaryEntry(id: number) {
  glossaryError.value = "";
  try {
    await request("/glossary/" + id, "DELETE");
    if (editingGlossaryId.value === id) editingGlossaryId.value = null;
    await loadGlossary();
    message.value = "Entrée du glossaire supprimée";
  } catch {
    glossaryError.value = "Suppression refusée";
  }
}
// #94 phase 2 : suggestions issues des corrections humaines, soumises à
// validation humaine explicite (accepter = ajout au glossaire, rejeter =
// plus jamais proposé). Aucune modification du texte canonique.
const glossarySuggestions = ref<any[]>([]);
async function loadGlossarySuggestions() {
  try {
    const r: any = await request("/glossary/suggestions");
    glossarySuggestions.value = r.suggestions ?? [];
  } catch {
    glossarySuggestions.value = [];
  }
}
async function acceptSuggestion(seq: number) {
  glossaryError.value = "";
  try {
    await request("/glossary/suggestions/" + seq + "/accept", "POST");
    await loadGlossary();
    await loadGlossarySuggestions();
    message.value = "Suggestion acceptée : terme ajouté au glossaire";
  } catch {
    glossaryError.value = "Suggestion introuvable ou déjà traitée";
  }
}
async function rejectSuggestion(seq: number) {
  glossaryError.value = "";
  try {
    await request("/glossary/suggestions/" + seq + "/reject", "POST");
    await loadGlossarySuggestions();
    message.value = "Suggestion rejetée";
  } catch {
    glossaryError.value = "Suggestion introuvable ou déjà traitée";
  }
}
async function toggleModelActive(profile: string, active: boolean) {
  modelsError.value = "";
  try {
    await request("/models/" + profile + "/active", "PUT", { active });
    await loadModels();
    await check();
    message.value = active ? "Profil activé" : "Profil désactivé";
  } catch {
    modelsError.value =
      "Activation refusée — installez et vérifiez le modèle d'abord";
  }
}
// #115 : renommage manuel du titre. Entrée valide, Échap annule, la perte de
// focus valide (règle documentée). La session ciblée est figée au départ pour
// #197 : le titre est directement visible et modifiable dans la barre (plus
// de bouton crayon). Entrée valide, Échap annule et restaure, la perte de
// focus valide (règle documentée et testée). Une session changée recharge
// le brouillon pour ne jamais renommer la mauvaise session.
const titleDraft = ref("");
function cancelRename() {
  if (doc.value) titleDraft.value = doc.value.title || "";
}
// #187 : proposition de titre locale (template), distincte du titre confirmé.
// Aucun appel distant : le template utilise le transcript de la session.
// Appliquer ne remplit que le brouillon ; la validation reste manuelle
// (Entrée/blur), donc réversible et jamais silencieuse.
const titleSuggestion = ref<string | null>(null);
async function suggestTitle() {
  if (!doc.value) return;
  const sid = doc.value.id;
  try {
    const r: any = await request("/sessions/" + sid + "/title/suggest");
    if (doc.value.id !== sid) return;
    if (!r.title) {
      titleSuggestion.value = null;
      message.value = "Titre indisponible : transcript vide";
    } else if (r.title === (doc.value.title || "")) {
      titleSuggestion.value = null;
      message.value = "Titre déjà à jour";
    } else {
      titleSuggestion.value = r.title;
    }
  } catch {
    titleSuggestion.value = null;
    message.value = "Proposition de titre indisponible";
  }
}
function applyTitleSuggestion() {
  if (titleSuggestion.value) titleDraft.value = titleSuggestion.value;
  titleSuggestion.value = null;
}
async function saveTitle() {
  if (!doc.value) return;
  const title = titleDraft.value.trim();
  if (!title) {
    message.value = "Titre refusé (vide)";
    cancelRename();
    return;
  }
  if (title === doc.value.title) return; // inchangé : aucune requête
  try {
    const r = await request("/sessions/" + doc.value.id + "/title", "PUT", {
      title,
    });
    doc.value.title = r.title;
    titleDraft.value = r.title;
    await refresh();
    message.value = "Titre renommé";
  } catch {
    message.value = "Titre refusé (vide ou trop long)";
    cancelRename();
  }
}
// #115 phase 1b : bascule l'état ouvert/fermé de la cible d'acquisition.
async function toggleTarget() {
  if (!doc.value) return;
  const opening = !doc.value.is_open;
  try {
    await request(
      "/sessions/" + doc.value.id + (opening ? "/open" : "/close"),
      "POST",
    );
    doc.value.is_open = opening;
    await refresh();
    message.value = opening
      ? "Conversation ouverte (cible acquisition)"
      : "Conversation fermée";
  } catch {
    message.value = "Action refusée";
  }
}
// #180 phase 3 : états du pipeline de la session courante.
async function loadPipeline() {
  if (!doc.value) {
    pipelineSteps.value = [];
    return;
  }
  try {
    pipelineSteps.value = await request(
      "/sessions/" + doc.value.id + "/pipeline",
    );
  } catch {
    pipelineSteps.value = [];
  }
}
async function cancelPipelineStep(key: string) {
  try {
    await request(
      "/sessions/" + doc.value.id + "/pipeline/" + key + "/cancel",
      "POST",
    );
    await loadPipeline();
    message.value = "Étape annulée";
  } catch {
    message.value = "Annulation refusée";
  }
}
async function retryPipelineStep(key: string) {
  try {
    await request(
      "/sessions/" + doc.value.id + "/pipeline/" + key + "/retry",
      "POST",
    );
    await loadPipeline();
    message.value = "Étape relancée";
  } catch {
    message.value = "Relance refusée";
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
function numberOrNull(value: any) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
function formatMetric(value: any, suffix = "") {
  const number = numberOrNull(value);
  return number === null ? "indisponible" : `${number}${suffix}`;
}
function formatSeconds(value: any) {
  return formatMetric(value, " s");
}
// #206 phase 2 : ventilation live/retraitement d'un segment de file, honnetement
// « indéterminé » pour les jobs sans marqueur d'origine (jamais inventé).
function originBreakdown(s: any): string {
  const by = s.by_origin;
  if (!by || typeof by !== "object") return "";
  const parts: string[] = [];
  const live = numberOrNull(by.live);
  const reprocess = numberOrNull(by.reprocess);
  const unknown = numberOrNull(by.unknown);
  if (live) parts.push(`live ${live}`);
  if (reprocess) parts.push(`retraitement ${reprocess}`);
  if (unknown) parts.push(`indéterminé ${unknown}`);
  return parts.length ? ` (${parts.join(" · ")})` : "";
}
function jobCount(states: string[]) {
  if (!Array.isArray(health.value?.jobs)) return null;
  let total = 0;
  for (const job of health.value.jobs) {
    if (!states.includes(job.state)) continue;
    const count = numberOrNull(job.count);
    if (count === null) return null;
    total += count;
  }
  return total;
}
const pendingJobs = computed(() => jobCount(["pending"]));
const runningJobs = computed(() => jobCount(["running"]));
const cancellingJobs = computed(() => jobCount(["cancelling"]));
// #206 : ventilation de la file par modèle (profil) et état. Chaque segment
// garde ses propres valeurs (arriéré audio, ancienneté) : aucune addition
// entre segments. Un profil configuré sans travail reste listé (contrairement
// à un profil non configuré sans segment), et une métrique absente reste
// « indisponible » via formatSeconds.
const queueSegments = computed(() => {
  if (!Array.isArray(health.value?.jobs)) return null;
  const configured = new Set<string>(cfg.value?.profiles ?? []);
  const labels: Record<string, string> = {};
  for (const m of modelsCatalog.value) labels[m.profile] = m.label;
  const profiles = new Set<string>(configured);
  for (const j of health.value.jobs) profiles.add(j.profile);
  return Array.from(profiles)
    .sort()
    .map((profile) => ({
      profile,
      label: labels[profile] ?? profile,
      configured: configured.has(profile),
      segments: health.value.jobs.filter((j: any) => j.profile === profile),
    }));
});
const captureAlert = computed(() =>
  [
    "unknown",
    "no_source",
    "capture_degraded",
    "stt_failure",
    "capture_stale",
    "capture_blocked",
    "capture_no_space",
    "capture_enum_error",
    "capture_source_lost",
    "capture_source_blocked",
  ].includes(health.value?.capture_assessment),
);
const samplesAlert = computed(
  () =>
    (numberOrNull(health.value?.pending_clips) ?? 0) > 0 ||
    (numberOrNull(health.value?.tiny_empty) ?? 0) > 0,
);
const storageAlert = computed(
  () =>
    !!health.value &&
    (health.value.mounted === false || health.value.space === false),
);
const connectivityLabel = computed(() => {
  const sse = !doc.value
    ? "indisponible"
    : sseConnected.value
      ? "connecté"
      : "reconnexion";
  return `API : ${apiConnected.value ? "connectée" : "indisponible"} · SSE : ${sse}`;
});
const recordLabel = computed(() => {
  if (
    typeof health.value?.record !== "boolean" ||
    typeof health.value?.live !== "boolean"
  )
    return "Record/Live : indisponible";
  return `Record : ${health.value.record ? "actif" : "arrêté"} · Live : ${health.value.live ? "actif" : "inactif"}`;
});
const captureLabel = computed(() => {
  const labels: Record<string, string> = {
    capture_stopped: "arrêtée",
    capture_ok: "active",
    capture_degraded: "dégradée",
    capture_stale: "périmée",
    capture_starting: "démarrage",
    capture_blocked: "bloquée",
    capture_no_space: "disque plein (libérer de l'espace)",
    capture_enum_error: "sources audio illisibles (vérifier PipeWire)",
    capture_source_lost: "source perdue (vérifier les entrées audio)",
    capture_source_blocked: "source muette (blocage partiel)",
    no_source: "aucune source",
    stt_failure: "échec STT",
    unknown: "indisponible",
  };
  if (!health.value) return "Capture : indisponible";
  return `Capture : ${labels[health.value.capture_assessment] ?? "indisponible"}`;
});
const streamsLabel = computed(() => {
  const streams = numberOrNull(health.value?.streams);
  return streams === null ? "Flux : indisponible" : `${streams} flux actifs`;
});
const queueLabel = computed(() => {
  if (pendingJobs.value === null || runningJobs.value === null)
    return "File STT : indisponible";
  const cancelling = cancellingJobs.value;
  return `File STT : ${pendingJobs.value} en attente · ${runningJobs.value} en cours${cancelling ? ` · ${cancelling} arrêt en cours` : ""}`;
});
const latencyLabel = computed(() => {
  const final = health.value?.latency_ms?.tiny_final;
  const count = numberOrNull(final?.count);
  const p95 = numberOrNull(final?.p95);
  return !count || p95 === null
    ? "Latence STT : indisponible"
    : `STT final : p95 ${p95} ms`;
});
const samplesLabel = computed(() => {
  const pending = numberOrNull(health.value?.pending_clips);
  const empty = numberOrNull(health.value?.tiny_empty);
  if (pending === null || empty === null) return "Extraits : indisponibles";
  return `Extraits : ${samplesAlert.value ? "attention · " : ""}${pending} à récupérer · ${empty} Tiny vide`;
});
const storageLabel = computed(() => {
  if (
    typeof health.value?.mounted !== "boolean" ||
    typeof health.value?.space !== "boolean"
  )
    return "Stockage : indisponible";
  return `${health.value.mounted ? "Stockage accessible" : "Alerte : volume déconnecté"}${health.value.space ? "" : " · espace insuffisant"}`;
});
const diagnosticTitles: Record<string, string> = {
  connectivity: "Connectivité",
  record: "Record et Live",
  capture: "Capture",
  streams: "Flux actifs",
  queue: "File STT",
  latency: "Latence moteur hors affichage",
  samples: "Extraits et stockage",
};
const diagnosticTitle = computed(
  () => diagnosticTitles[diagnosticSection.value] ?? "Diagnostic",
);
async function openDiagnostic(section: string, event: MouseEvent) {
  // #194 : le deuxième clic sur le bouton de la section ouverte replie le
  // panneau ; un clic sur une autre section change de section sans replier.
  if (diagnosticsOpen.value && diagnosticSection.value === section) {
    await closeDiagnostic();
    return;
  }
  diagnosticTrigger = event.currentTarget as HTMLElement;
  diagnosticSection.value = section;
  diagnosticsOpen.value = true;
  await nextTick();
  document.getElementById(`diagnostic-${section}`)?.focus();
}
async function closeDiagnostic() {
  diagnosticsOpen.value = false;
  await nextTick();
  diagnosticTrigger?.focus();
}
// #203 : copie le diagnostic de la section courante en texte brut dans le
// presse-papiers, sans HTML ni autres sections. Succès/échec annoncés via
// la zone de statut accessible, sans simuler une copie en cas d'échec.
async function copyDiagnostic() {
  const target = document.getElementById(
    `diagnostic-${diagnosticSection.value}`,
  );
  if (!target) return;
  try {
    await navigator.clipboard.writeText(target.innerText);
    message.value = "Diagnostic copié";
  } catch {
    message.value = "Copie impossible : presse-papiers indisponible";
  }
}
// #115 phase 3 : légende en panneau superposé. Les kinds affichés sont ceux
// réellement présents dans les décorations du document courant ; le référentiel
// (label + classe CSS) est partagé avec decorations.ts. La session est
// rechargée à l'ouverture car doc.decorations est figé depuis le select.
const legendKinds = ref<ReturnType<typeof legendEntries>>([]);
async function openLegend(event: MouseEvent) {
  legendTrigger = event.currentTarget as HTMLElement;
  if (doc.value) {
    try {
      const fresh = await request("/sessions/" + doc.value.id);
      legendKinds.value = legendEntries(
        (fresh.decorations ?? []).map((d: any) => d.kind),
      );
    } catch {
      legendKinds.value = [];
    }
  } else {
    legendKinds.value = [];
  }
  legendOpen.value = true;
  await nextTick();
  document.getElementById("legend-panel")?.focus();
}
async function closeLegend() {
  legendOpen.value = false;
  await nextTick();
  legendTrigger?.focus();
}
function onDocumentClick(event: MouseEvent) {
  if (!legendOpen.value) return;
  const target = event.target as HTMLElement;
  if (target.closest(".legend-panel") || target.closest(".legend-button"))
    return;
  closeLegend();
}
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
  const [docs, versions, current, assignments, conflicts] = await Promise.all([
    request(path + "/documents"),
    request(path + "/raw"),
    request(path),
    request(path + "/speakers/assignments").catch(() => []),
    request(path + "/speakers/conflicts").catch(() => []),
  ]);
  if (id !== doc.value.id) return;
  documents.value = docs;
  raw.value = versions;
  doc.value = current;
  speakerAssignments.value = assignments;
  speakerConflicts.value = conflicts;
}
// #115 phase 4 : locuteurs. Réutilise les services existants (confirmation,
// conflits, réassignation) ; aucune action simulée.
async function confirmSpeaker(alias: string) {
  await request(
    "/sessions/" +
      doc.value.id +
      "/speakers?alias=" +
      encodeURIComponent(alias),
    "POST",
  );
  await details();
}
async function reassignAsset(asset: string, newAlias: string) {
  const alias = newAlias.trim();
  if (!alias) {
    message.value = "Alias de réassignation vide";
    return;
  }
  try {
    await request("/sessions/" + doc.value.id + "/speakers/reassign", "POST", {
      asset,
      new_alias: alias,
    });
    message.value = "Asset réassigné à @" + alias;
    await details();
  } catch {
    message.value = "Réassignation refusée (asset introuvable)";
  }
}
function reassignFromEvent(asset: string, event: Event) {
  const input = event.target as HTMLInputElement;
  reassignAsset(asset, input.value);
  input.value = "";
}
// #235 : attribution des locuteurs au niveau du passage de texte.
// L'insertion d'un alias `@speakerN:` en début de ligne du curseur passe par
// l'édition normale du transcript (sauvegarde et provenance existantes).
async function assignSpeakerAtCursor() {
  if (!view || !doc.value) return;
  try {
    const r: any = await request(
      "/sessions/" + doc.value.id + "/speakers/next-alias",
    );
    const alias: string = r.alias;
    const line = view.state.doc.lineAt(view.state.selection.main.head);
    const existing = view.state.doc.sliceString(line.from, line.to);
    if (/^@[^:\n]+:/.test(existing)) {
      message.value = "Ce passage a déjà un locuteur";
      return;
    }
    view.dispatch({ changes: { from: line.from, insert: `@${alias}: ` } });
    message.value = `Alias @${alias} inséré — renomme-le si besoin`;
    await reloadDocIfIdle();
  } catch {
    message.value = "Attribution impossible";
  }
}
// #235 : recharge le document une fois l'édition synchronisée (délai borné),
// pour que les alias @ insérés apparaissent dans le panneau Locuteurs sans
// rechargement manuel. N'écrase jamais une édition encore en cours.
async function reloadDocIfIdle() {
  if (!view || !doc.value) return;
  for (let i = 0; i < 100; i++) {
    if (!busy && !inFlight && view.state.doc.toString() === shadow) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  if (busy || inFlight || view.state.doc.toString() !== shadow) return;
  const s = await request("/sessions/" + doc.value.id);
  shadow = s.body;
  rev = s.rev;
  doc.value = s;
  await details();
}
// #235 : désolidarisation — retire le label `@alias:` du texte de la session
// (édition tracée côté backend), puis resynchronise l'éditeur et le panneau.
async function detachSpeaker(alias: string) {
  if (!doc.value) return;
  try {
    await request(
      "/sessions/" + doc.value.id + "/speakers/" + encodeURIComponent(alias),
      "DELETE",
    );
    const s = await request("/sessions/" + doc.value.id);
    shadow = s.body;
    rev = s.rev;
    doc.value = s;
    dispatchTo(shadow);
    await details();
    message.value = `Attribution @${alias} retirée du texte`;
  } catch {
    message.value = "Désolidarisation impossible";
  }
}
const speakersEl = ref<HTMLDetailsElement | null>(null); // #197 : panneau locuteurs piloté depuis la barre
function toggleSpeakers() {
  const el = speakersEl.value;
  if (el) el.open = !el.open;
}
const speakerStates = computed(() => {
  const profiles: Record<string, number | null> = doc.value?.profiles ?? {};
  const conflictAliases = new Set(
    speakerConflicts.value.map((c: any) => String(c.alias).toLowerCase()),
  );
  return Object.keys(profiles).map((alias) => ({
    alias,
    confirmed: profiles[alias] != null,
    conflict: conflictAliases.has(alias.toLowerCase()),
  }));
});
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
    await loadModels();
    await loadGlossary(); // #94 phase 1 : glossaire local
    await loadGlossarySuggestions(); // #94 phase 2 : suggestions de corrections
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
      check().catch(() => {});
      // #198 : rafraîchit la coloration syntaxique sans rechargement.
      // Recharge les decorations légères de la session courante et les
      // applique si elles ont changé ; ne perturbe ni frappe, curseur,
      // sélection, scroll ni édition live (dispatch({}) ne touche au doc).
      if (doc.value && view && showDecorations.value) {
        const sid = doc.value.id;
        request("/sessions/" + sid + "/decorations")
          .then((decorations) => {
            if (doc.value?.id !== sid) return;
            const json = JSON.stringify(decorations);
            if (json !== lastDecorationsJson) {
              lastDecorationsJson = json;
              if (doc.value) doc.value.decorations = decorations;
              setDecorations(view, decorations, true);
            }
          })
          .catch(() => {});
      }
    }, 4000);
  } catch {
    message.value = "Connexion impossible · lancez ambient open";
  }
  document.addEventListener("click", onDocumentClick);
});

onUnmounted(() => {
  document.removeEventListener("click", onDocumentClick);
});
</script>
<template>
  <div class="topbar">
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
    <nav
      class="health-bar"
      aria-label="État du fonctionnement"
      aria-live="polite"
    >
      <button
        type="button"
        :class="{ warning: !apiConnected }"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'connectivity'"
        aria-controls="diagnostic-connectivity"
        @click="openDiagnostic('connectivity', $event)"
      >
        {{ connectivityLabel }}
      </button>
      <button
        type="button"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'record'"
        aria-controls="diagnostic-record"
        @click="openDiagnostic('record', $event)"
      >
        {{ recordLabel }}
      </button>
      <button
        type="button"
        :class="{ warning: captureAlert }"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'capture'"
        aria-controls="diagnostic-capture"
        @click="openDiagnostic('capture', $event)"
      >
        {{ captureLabel }}
      </button>
      <button
        type="button"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'streams'"
        aria-controls="diagnostic-streams"
        @click="openDiagnostic('streams', $event)"
      >
        {{ streamsLabel }}
      </button>
      <button
        type="button"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'queue'"
        aria-controls="diagnostic-queue"
        @click="openDiagnostic('queue', $event)"
      >
        {{ queueLabel }}
      </button>
      <button
        type="button"
        title="Mesure moteur hors affichage"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'latency'"
        aria-controls="diagnostic-latency"
        @click="openDiagnostic('latency', $event)"
      >
        {{ latencyLabel }}
      </button>
      <button
        type="button"
        :class="{ warning: samplesAlert }"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'samples'"
        aria-controls="diagnostic-samples"
        @click="openDiagnostic('samples', $event)"
      >
        {{ samplesLabel }}
      </button>
      <button
        type="button"
        :class="{ warning: storageAlert }"
        :aria-expanded="diagnosticsOpen && diagnosticSection === 'samples'"
        aria-controls="diagnostic-samples"
        @click="openDiagnostic('samples', $event)"
      >
        {{ storageLabel }}
      </button>
    </nav>
  </div>
  <section
    v-if="diagnosticsOpen"
    class="diagnostics"
    aria-label="Diagnostics détaillés"
    @keydown.esc="closeDiagnostic"
  >
    <div class="diagnostics-header">
      <b>{{ diagnosticTitle }}</b>
      <button
        type="button"
        aria-label="Copier le diagnostic dans le presse-papiers"
        @click="copyDiagnostic"
      >
        Copier
      </button>
      <button
        type="button"
        aria-label="Fermer les diagnostics"
        @click="closeDiagnostic"
      >
        Fermer
      </button>
    </div>
    <div
      :id="`diagnostic-${diagnosticSection}`"
      class="diagnostic-target"
      tabindex="-1"
    >
      <template v-if="diagnosticSection === 'connectivity'">
        <p>API : {{ apiConnected ? "connectée" : "indisponible" }}</p>
        <p>
          SSE :
          {{
            !doc ? "indisponible" : sseConnected ? "connecté" : "reconnexion"
          }}
        </p>
      </template>
      <template v-else-if="diagnosticSection === 'record'">
        <template v-if="health">
          <p>
            Record :
            {{
              typeof health.record === "boolean"
                ? health.record
                  ? "actif"
                  : "arrêté"
                : "indisponible"
            }}
          </p>
          <p>
            Live :
            {{
              typeof health.live === "boolean"
                ? health.live
                  ? "actif"
                  : "inactif"
                : "indisponible"
            }}
          </p>
        </template>
        <p v-else>Record/Live : indisponible</p>
      </template>
      <template v-else-if="diagnosticSection === 'capture'">
        <template v-if="health">
          <p>{{ captureLabel }}</p>
          <p>État publié : {{ health.capture_assessment ?? "indisponible" }}</p>
          <p>Sources détectées : {{ formatMetric(health.sources) }}</p>
        </template>
        <p v-else>Capture : indisponible</p>
      </template>
      <template v-else-if="diagnosticSection === 'streams'">
        <p>{{ streamsLabel }}</p>
      </template>
      <template v-else-if="diagnosticSection === 'queue'">
        <template v-if="health">
          <p>
            Live / Retraitement : ventilé par origine des jobs quand elle est
            connue (capture = live, retraitement ciblé = retraitement) ; les
            jobs antérieurs au marquage restent « indéterminé ».
          </p>
          <p>
            <small
              >En attente : job créé non commencé · En cours : traitement en
              cours · Arrêt en cours : annulation demandée · Arriéré audio :
              durée audio restant à traiter · Ancienneté : temps depuis la
              création du plus ancien job non terminé du segment. Une métrique
              absente reste « indisponible ».</small
            >
          </p>
          <div
            v-for="g in queueSegments ?? []"
            :key="g.profile"
            class="queue-profile"
          >
            <p>
              <b>{{ g.label }}</b>
              ({{ g.profile }}) ·
              {{ g.configured ? "configuré" : "non configuré" }}
            </p>
            <p v-if="!g.segments.length">
              <small>Aucun travail pour ce modèle.</small>
            </p>
            <p v-for="s in g.segments" :key="s.state">
              {{ jobLabels[s.state] ?? s.state }} : {{ s.count
              }}{{ originBreakdown(s) }} · arriéré audio
              {{ formatSeconds(s.backlog_seconds) }} · plus ancien
              {{ formatSeconds(s.oldest_age_s) }}
            </p>
          </div>
          <p>
            Total (tous modèles) : {{ formatMetric(pendingJobs) }} en attente ·
            {{ formatMetric(runningJobs) }} en cours ·
            {{ formatMetric(cancellingJobs) }} arrêt en cours
          </p>
          <p>
            Audio en attente (total) :
            {{ formatSeconds(health.backlog_seconds) }}
          </p>
          <p>
            Plus ancien travail (total) :
            {{ formatSeconds(health.oldest_job_age) }}
          </p>
          <p>
            Plus ancien extrait en capture :
            {{ formatSeconds(health.pending_oldest_age_s) }}
          </p>
        </template>
        <p v-else>File STT : indisponible</p>
      </template>
      <template v-else-if="diagnosticSection === 'latency'">
        <template v-if="health">
          <p>Mesures moteur hors affichage, sans latence UI déduite.</p>
          <p
            v-for="(label, key) in {
              first_partial: 'Premier texte',
              tiny_final: 'Texte final',
            }"
            :key="key"
          >
            {{ label }} :
            <template v-if="health.latency_ms?.[key]?.count">
              dernière {{ formatMetric(health.latency_ms[key].last, " ms") }},
              p95 {{ formatMetric(health.latency_ms[key].p95, " ms") }},
              {{ health.latency_ms[key].count }} mesures
            </template>
            <template v-else>indisponible</template>
          </p>
        </template>
        <p v-else>Latence STT : indisponible</p>
      </template>
      <template v-else-if="diagnosticSection === 'samples'">
        <template v-if="health">
          <p>Extraits à récupérer : {{ formatMetric(health.pending_clips) }}</p>
          <p>Tiny sans texte final : {{ formatMetric(health.tiny_empty) }}</p>
          <p v-if="samplesAlert">
            Alerte : des extraits à récupérer ou des finales Tiny vides sont
            présents.
          </p>
          <p>{{ storageLabel }}</p>
          <p>Purge bloquée : {{ formatMetric(health.purge_blocked) }}</p>
        </template>
        <p v-else>Extraits et stockage : indisponibles</p>
      </template>
    </div>
    <details v-if="health">
      <summary>Diagnostic technique</summary>
      <pre>{{ JSON.stringify(health, null, 2) }}</pre>
    </details>
    <p v-else>Diagnostic technique indisponible</p>
  </section>
  <section
    v-if="legendOpen"
    id="legend-panel"
    class="legend-panel"
    role="dialog"
    aria-label="Légende des décorations"
    tabindex="-1"
    @keydown.esc="closeLegend"
  >
    <div class="legend-header">
      <b>Légende</b>
      <button type="button" aria-label="Fermer la légende" @click="closeLegend">
        Fermer
      </button>
    </div>
    <ul v-if="legendKinds.length" class="legend-list">
      <li v-for="entry in legendKinds" :key="entry.kind">
        <span :class="entry.className" class="legend-swatch">Aperçu</span>
        {{ entry.label }}
      </li>
    </ul>
    <p v-else>Aucune décoration dans ce document.</p>
  </section>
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
        }}<small v-if="s.is_open" class="target-badge">ouverte</small
        ><small>{{ new Date(s.created * 1000).toLocaleString("fr") }}</small>
      </button>
    </aside>
    <section>
      <div v-if="doc" class="bar">
        <button
          :aria-label="
            doc.pin ? 'Désépingler la conversation' : 'Épingler la conversation'
          "
          :title="
            doc.pin ? 'Désépingler la conversation' : 'Épingler la conversation'
          "
          @click="
            request(
              '/sessions/' + doc.id + '/pin?value=' + !doc.pin,
              'PUT',
            ).then((v) => (doc.pin = v))
          "
        >
          {{ doc.pin ? "★" : "☆" }}
        </button>
        <input
          v-model="titleDraft"
          class="title-input title-direct"
          aria-label="Titre de la session"
          title="Titre de la conversation (Entrée valide, Échap annule)"
          @keydown.enter="saveTitle"
          @keydown.esc="cancelRename"
          @blur="saveTitle"
        />
        <button
          aria-label="Proposer un titre automatiquement"
          title="Proposition de titre locale depuis le transcript"
          @click="suggestTitle"
        >
          ✨
        </button>
        <span v-if="titleSuggestion" class="title-suggest">
          Proposition : {{ titleSuggestion }}
          <button @click="applyTitleSuggestion">Utiliser</button>
          <button
            aria-label="Ignorer la proposition de titre"
            @click="titleSuggestion = null"
          >
            Ignorer
          </button>
        </span>
        <button
          class="target-toggle"
          :aria-label="
            doc.is_open
              ? 'Fermer la conversation (cible acquisition)'
              : 'Ouvrir la conversation comme cible acquisition'
          "
          :title="
            doc.is_open
              ? 'Conversation ouverte : elle reçoit les nouveaux extraits'
              : 'Conversation fermée : consultable mais ne reçoit plus d’extraits'
          "
          @click="toggleTarget"
        >
          {{ doc.is_open ? "●" : "○" }}
        </button>
        <button
          class="pipeline-toggle"
          aria-label="États du pipeline de la session"
          title="Pipeline de la session"
          :aria-expanded="pipelineOpen"
          aria-controls="pipeline-panel"
          @click="
            pipelineOpen = !pipelineOpen;
            loadPipeline();
          "
        >
          ⛓
          <span v-if="pipelineSteps.length" class="target-badge">{{
            pipelineSteps.length
          }}</span>
        </button>
        <div v-if="pipelineOpen" id="pipeline-panel" class="pipeline-panel">
          <p v-if="!pipelineSteps.length">Aucun pipeline défini.</p>
          <div v-for="s in pipelineSteps" :key="s.key" class="pipeline-row">
            <b>{{ s.key }}</b>
            <small>{{ s.kind }}</small>
            <span class="pipeline-state" :data-state="s.state">{{
              s.state
            }}</span>
            <button
              v-if="['pending', 'retry', 'waiting'].includes(s.state)"
              @click="cancelPipelineStep(s.key)"
            >
              Annuler
            </button>
            <button
              v-if="['failed', 'cancelled', 'blocked'].includes(s.state)"
              @click="retryPipelineStep(s.key)"
            >
              Relancer
            </button>
          </div>
        </div>
        <button
          v-if="speakerStates.length"
          aria-label="Afficher les locuteurs"
          title="Locuteurs"
          @click="toggleSpeakers"
        >
          👥
        </button>
        <button
          v-if="doc"
          aria-label="Attribuer un locuteur au passage"
          title="Insérer un alias @speaker au passage (ligne du curseur)"
          @click="assignSpeakerAtCursor"
        >
          @+
        </button>
        <button
          class="legend-button"
          aria-label="Afficher la légende"
          title="Légende"
          :aria-expanded="legendOpen"
          aria-controls="legend-panel"
          @click="openLegend"
        >
          (i)
        </button>
        <span aria-live="polite">{{ state }}</span><template v-if="blocked"
          ><button @click="resolveKeep">Garder ma correction</button
          ><button @click="resolveRemote">Utiliser le texte distant</button
          ><button @click="forkDraft">Sauver dans une copie</button></template
        ><button
          @click="details"
          aria-label="Afficher l’audio et les versions"
          title="Audio et versions"
        >
          🎧</button
        ><button
          title="Extrait approximatif · Ctrl+Espace"
          aria-label="Écouter un extrait audio"
          @click="preview"
        >
          ▶</button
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
        <details
          v-if="speakerStates.length"
          ref="speakersEl"
          class="speakers-panel"
        >
          <summary>
            Locuteurs ({{ speakerStates.length }})
            <span v-if="speakerConflicts.length" class="speakers-alert">
              {{ speakerConflicts.length }} conflit(s)
            </span>
          </summary>
          <ul class="speakers-list">
            <li v-for="s in speakerStates" :key="s.alias">
              <span>
                @{{ s.alias }}
                <span v-if="s.confirmed" class="speakers-ok">confirmé</span>
                <span v-else class="speakers-proposed">proposé</span>
                <span v-if="s.conflict" class="speakers-alert">conflit</span>
              </span>
              <button
                v-if="!s.confirmed"
                :aria-label="`Confirmer le locuteur ${s.alias}`"
                @click="confirmSpeaker(s.alias)"
              >
                Confirmer
              </button>
              <button
                :aria-label="`Retirer l’attribution @${s.alias} du texte`"
                @click="detachSpeaker(s.alias)"
              >
                Retirer du texte
              </button>
            </li>
          </ul>
          <div v-if="speakerConflicts.length" class="speakers-conflicts">
            <p
              v-for="(c, i) in speakerConflicts"
              :key="i"
              class="speakers-conflict"
            >
              <template v-if="c.type === 'multiple_profiles'">
                @{{ c.alias }} assigné à plusieurs profils (
                {{ c.assets.join(", ") }}).
                <span
                  v-for="asset in c.assets"
                  :key="asset"
                  class="speakers-reassign"
                >
                  {{ asset }}
                  <input
                    :aria-label="`Nouvel alias pour ${asset}`"
                    placeholder="nouvel @alias"
                    @keydown.enter="reassignFromEvent(asset, $event)"
                  />
                </span>
              </template>
              <template v-else>
                {{ c.message || `@${c.alias} : ${c.type}` }}
              </template>
            </p>
          </div>
          <div v-if="speakerAssignments.length" class="speakers-assignments">
            <p v-for="a in speakerAssignments" :key="a.id">
              @{{ a.alias }} · {{ a.asset }} · {{ a.origin }} ·
              {{ a.provenance }}
            </p>
          </div>
        </details>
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
        <h3>Catalogue des modèles</h3>
        <p v-if="modelsError" role="alert" class="badge alert">
          {{ modelsError }}
        </p>
        <div v-for="m in modelsCatalog" :key="m.profile" class="model-row">
          <b>{{ m.label }}</b>
          <small>{{ m.licence }} · {{ m.role }}</small>
          <small v-if="m.note">{{ m.note }}</small>
          <span>{{
            m.installed && m.verified
              ? "installé · checksum vérifié"
              : m.installable
                ? "non installé"
                : "installation CLI"
          }}</span>
          <button
            v-if="m.installable && !m.installed"
            :disabled="installing === m.profile"
            @click="installModel(m.profile)"
          >
            {{ installing === m.profile ? "Installation…" : "Installer" }}
          </button>
          <button
            v-if="m.installed && m.verified"
            @click="toggleModelActive(m.profile, !m.active)"
          >
            {{ m.active ? "Désactiver" : "Activer" }}
          </button>
        </div>
        <h3>Glossaire</h3>
        <p>
          <small
            >Termes et corrections locaux, soumis à validation humaine. Aucune
            modification automatique du document.</small
          >
        </p>
        <label>
          <input type="checkbox" v-model="cfg.tiny_glossary" />
          Favoriser les termes validés dans TinyASR
        </label>
        <p>
          <small
            >À partir du prochain extrait, avec un moteur TinyASR reconstruit
            pour le glossaire. Jusqu’à 32 termes récents, en local.</small
          >
        </p>
        <p v-if="glossaryError" role="alert" class="badge alert">
          {{ glossaryError }}
        </p>
        <div
          v-for="e in glossaryEntries"
          :key="e.id"
          class="model-row glossary-row"
        >
          <template v-if="editingGlossaryId === e.id">
            <input
              v-model="editGlossaryTerm"
              aria-label="Terme en cours d’édition"
            />
            <input
              v-model="editGlossaryReplacement"
              aria-label="Correction en cours d’édition"
              placeholder="Correction"
            />
            <button @click="saveGlossaryEdit(e.id)">Enregistrer</button>
            <button @click="editingGlossaryId = null">Annuler</button>
          </template>
          <template v-else>
            <b>{{ e.term }}</b>
            <small v-if="e.replacement">→ {{ e.replacement }}</small>
            <button @click="startGlossaryEdit(e)">Modifier</button>
            <button
              :aria-label="`Supprimer le terme ${e.term}`"
              @click="removeGlossaryEntry(e.id)"
            >
              Supprimer
            </button>
          </template>
        </div>
        <form class="glossary-add" @submit.prevent="addGlossaryEntry">
          <input
            v-model="newGlossaryTerm"
            placeholder="Terme"
            aria-label="Nouveau terme du glossaire"
          />
          <input
            v-model="newGlossaryReplacement"
            placeholder="Correction (optionnel)"
            aria-label="Correction du nouveau terme"
          />
          <button type="submit">Ajouter</button>
        </form>
        <p>
          <b>Suggestions de corrections</b>
          <small> · Observations locales conservées au plus 30 jours</small>
        </p>
        <p v-if="!glossarySuggestions.length">
          <small>Aucune suggestion en attente.</small>
        </p>
        <div
          v-for="s in glossarySuggestions"
          :key="s.seq"
          class="model-row glossary-suggestion"
        >
          <b>{{ s.term }}</b>
          <small
            >→ {{ s.replacement }} · {{ s.occurrences }} correction{{
              s.occurrences > 1 ? "s" : ""
            }}
            dans {{ s.sessions }} session{{ s.sessions > 1 ? "s" : "" }}</small
          >
          <button @click="acceptSuggestion(s.seq)">Accepter</button>
          <button
            :aria-label="`Rejeter la suggestion ${s.term}`"
            @click="rejectSuggestion(s.seq)"
          >
            Rejeter
          </button>
        </div>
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
        <h3>Providers nommés</h3>
        <p>
          <small
            >Registre de providers distants (#20). Chaque usage distant exige un
            consentement explicite, désactivé par défaut. Les clés API restent
            stockées séparément.</small
          >
        </p>
        <div
          v-for="(p, index) in cfg.providers"
          :key="index"
          class="provider-entry"
        >
          <input
            v-model="p.name"
            placeholder="Nom du provider"
            :aria-label="`Nom du provider ${index}`"
          />
          <label><input type="checkbox" v-model="p.enabled" />Activé</label>
          <input
            v-model="p.url"
            placeholder="URL HTTPS"
            :aria-label="`URL du provider ${p.name || index}`"
          />
          <input
            v-model="p.summary_model"
            placeholder="Modèle résumé"
            :aria-label="`Modèle résumé de ${p.name || index}`"
          />
          <input
            v-model="p.stt_model"
            placeholder="Modèle audio"
            :aria-label="`Modèle audio de ${p.name || index}`"
          />
          <label
            >Quota/jour
            <input
              v-model.number="p.quota_per_day"
              type="number"
              min="0"
              :aria-label="`Quota journalier de ${p.name || index}`"
          /></label>
          <button
            @click="cfg.providers.splice(index, 1)"
            :aria-label="`Supprimer le provider ${p.name || index}`"
          >
            ✕
          </button>
        </div>
        <button
          @click="
            cfg.providers.push({
              name: '',
              url: '',
              summary_model: '',
              stt_model: '',
              enabled: true,
              quota_per_day: 0,
            })
          "
        >
          + Ajouter un provider
        </button>
        <h4>Affectation par usage</h4>
        <label
          >Résumé :
          <select v-model="cfg.usage_provider.summary">
            <option value="">(ancien provider unique)</option>
            <option v-for="p in cfg.providers" :value="p.name">
              {{ p.name }}
            </option>
          </select>
        </label>
        <label
          >STT distant :
          <select v-model="cfg.usage_provider.stt">
            <option value="">(ancien provider unique)</option>
            <option v-for="p in cfg.providers" :value="p.name">
              {{ p.name }}
            </option>
          </select>
        </label>
        <label
          ><input type="checkbox" v-model="cfg.allow_documents" />Autoriser la
          génération de documents distants</label
        >
        <label
          ><input type="checkbox" v-model="cfg.allow_diagnostic" />Autoriser
          l’envoi de diagnostics distants</label
        >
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
#app {
  display: flex;
  flex-direction: column;
  height: 100dvh;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 10;
  flex-shrink: 0;
}
.health-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  box-sizing: border-box;
  height: 52px;
  min-height: 52px;
  padding: 4px 20px;
  overflow-x: scroll;
  overflow-y: hidden;
  border-bottom: 1px solid var(--line);
  background: var(--paper);
}
.health-bar button {
  flex-shrink: 0;
  padding: 4px 8px;
  font-size: 12px;
  white-space: nowrap;
}
.warning {
  border-color: #9b5d00;
  background: var(--ambient-annotation-bg);
}
.diagnostics {
  flex-shrink: 0;
  max-height: 40dvh;
  padding: 8px 20px;
  overflow: auto;
  border-bottom: 1px solid var(--line);
  background: var(--paper);
}
.diagnostics-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.diagnostics p {
  padding: 4px 0;
}
.diagnostic-target:focus-visible {
  outline: 2px solid #168372;
  outline-offset: 4px;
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
.title-input {
  max-width: 240px;
  padding: 4px 8px;
}
.title-direct {
  flex: 1;
  min-width: 140px;
  max-width: 320px;
  font-weight: 600;
}
.title-suggest {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.legend-panel {
  position: fixed;
  top: 48px;
  right: 16px;
  z-index: 20;
  max-width: 340px;
  max-height: 70dvh;
  overflow: auto;
  padding: 12px 16px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--paper);
  box-shadow: 0 4px 16px rgb(0 0 0 / 18%);
}
.legend-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.legend-list {
  display: grid;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.legend-swatch {
  display: inline-block;
  min-width: 56px;
  margin-right: 8px;
  padding: 2px 6px;
  border: 1px solid var(--line);
  border-radius: 4px;
  text-align: center;
}
/* #201 : styles globaux des décorations, partagés avec le baseTheme
   CodeMirror (decorations.ts) via les MÊMES variables --ambient-*. Sans
   ces règles, les aperçus de la légende (hors CodeMirror) sont neutres. */
.ambient-annotation {
  background: var(--ambient-annotation-bg);
  border-left: 3px solid var(--ambient-annotation-border);
}
.ambient-tag {
  color: var(--ambient-tag-color);
}
.ambient-speaker {
  font-weight: 600;
  color: var(--ambient-speaker-color);
}
.ambient-human {
  background: var(--ambient-human-bg);
}
.ambient-partial {
  background: var(--ambient-partial-bg);
  text-decoration: underline dotted;
}
.ambient-consolidated {
  color: var(--ambient-consolidated-color);
}
.ambient-upgrade {
  background: var(--ambient-upgrade-bg);
}
.ambient-md-heading,
.ambient-md-bold,
.ambient-md-italic,
.ambient-md-code,
.ambient-md-bullet,
.ambient-md-numbered,
.ambient-md-link,
.ambient-md-quote {
  color: var(--ambient-md-color);
}
.ambient-md-heading {
  font-weight: 700;
}
.ambient-md-bold {
  font-weight: 600;
}
.ambient-md-italic {
  font-style: italic;
}
.ambient-md-code {
  font-family: monospace;
  background: var(--ambient-code-bg, #f8f9fa);
}
.ambient-md-link {
  text-decoration: underline;
}
.ambient-md-quote {
  border-left: 2px solid var(--ambient-md-color);
  padding-left: 8px;
}
.speakers-panel {
  width: 100%;
  margin-bottom: 10px;
}
.speakers-panel summary {
  cursor: pointer;
  font-weight: 600;
}
.speakers-list {
  display: grid;
  gap: 6px;
  margin: 8px 0;
  padding: 0;
  list-style: none;
}
.speakers-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.speakers-ok {
  color: #168372;
  font-weight: 600;
}
.speakers-proposed {
  opacity: 0.7;
}
.speakers-alert {
  color: #aa2837;
  font-weight: 600;
}
.speakers-conflicts {
  margin: 8px 0;
}
.speakers-conflict {
  margin: 4px 0;
}
.speakers-reassign {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 8px;
}
.speakers-reassign input {
  width: 120px;
  padding: 2px 6px;
}
.speakers-assignments p {
  margin: 2px 0;
  opacity: 0.8;
  font-size: 13px;
}
main {
  display: flex;
  flex: 1;
  min-height: 0;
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
.model-row {
  display: grid;
  gap: 4px;
  margin: 8px 0;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
}
.model-row button {
  justify-self: start;
}
.glossary-add {
  display: flex;
  gap: 6px;
  margin: 8px 0;
}
.badge {
  display: inline-block;
  padding: 1px 6px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 12px;
}
.badge.alert {
  border-color: var(--ink);
}
.target-badge {
  margin-left: 6px;
  padding: 0 6px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 11px;
}
.target-toggle {
  font-variant-numeric: tabular-nums;
}
.pipeline-panel {
  flex-basis: 100%;
  display: grid;
  gap: 4px;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
}
.pipeline-row {
  display: flex;
  gap: 8px;
  align-items: center;
}
.pipeline-state[data-state="completed"] {
  color: var(--ink);
  font-weight: 600;
}
.pipeline-state[data-state="failed"],
.pipeline-state[data-state="stale"] {
  font-weight: 600;
  text-decoration: underline;
}
.provider-entry {
  display: grid;
  gap: 4px;
  margin: 8px 0;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
}
.provider-entry input[type="number"] {
  width: 70px;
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
  flex-shrink: 0;
}
pre {
  white-space: pre-wrap;
}
</style>
