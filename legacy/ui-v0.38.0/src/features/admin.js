/**
 * Administration métier, explorateur OpenAPI et console SSE experte.
 *
 * Les dépendances runtime sont injectées par app.js afin de garder ce module
 * indépendant du boot de l'application et simple à tester/extraire davantage.
 */
export function createAdminFeature({
  api,
  state,
  API_CATALOG,
  CONTRACT_PATHS,
  hasOperation,
  esc,
  route,
  loading,
  errorBox,
  empty,
  refreshCaptureState,
  showToast,
  refreshRouteInPlace,
  apiItems,
  sttBackendCatalogView,
  diarizationBackendName,
  diarizationBackendCatalogView,
  captureSourcesPanel,
  sttRoutingSummary,
  adminJson,
  confirmAction,
  AmbientApiError,
  formatBytes,
}) {


async function renderAdmin() {
  const [runtimeResult, sttResult, metricsResult, recognitionResult, storageResult, sttBackendsResult, diarizationResult, diarizationBackendsResult, routingResult, captureSourcesResult] = await Promise.allSettled([
    api.status(), api.sttStatus(), api.metrics(),
    hasOperation("GET", "/api/v1/speaker-recognition/status") ? api.speakerRecognitionStatus() : Promise.resolve(null),
    hasOperation("GET", "/api/v1/storage") ? api.storage() : Promise.resolve(null),
    hasOperation("GET", "/api/v1/stt/backends") ? api.sttBackends() : Promise.resolve(null),
    hasOperation("GET", "/api/v1/diarization/status") ? api.diarizationStatus() : Promise.resolve(null),
    hasOperation("GET", "/api/v1/diarization/backends") ? api.diarizationBackends() : Promise.resolve(null),
    hasOperation("GET", CONTRACT_PATHS.sttRouting) ? api.sttRouting() : Promise.resolve(null),
    hasOperation("GET", CONTRACT_PATHS.captureSources) ? api.captureSources() : Promise.resolve({ items: [] }),
  ]);
  const runtime = adminSettled(runtimeResult);
  const stt = adminSettled(sttResult);
  const metrics = adminSettled(metricsResult);
  const recognition = adminSettled(recognitionResult);
  const storage = adminSettled(storageResult);
  const sttBackends = adminSettled(sttBackendsResult);
  const diarization = adminSettled(diarizationResult);
  const diarizationBackends = adminSettled(diarizationBackendsResult);
  const routing = adminSettled(routingResult);
  const captureSources = adminSettled(captureSourcesResult);
  return `
    <div class="page-head">
      <div><h1>Administration</h1><p>Fonctions avancées pour piloter et maintenir Ambient. Les catalogues STT/diarisation restent diagnostiques ; la sélection STT Live/Batch se fait par model_id depuis Status → STT lorsque le contrat l’autorise.</p></div>
      <div class="actions"><button class="btn secondary" id="admin-refresh" type="button">Rafraîchir</button><a class="btn ghost" href="/api-explorer" data-link>Explorateur OpenAPI</a></div>
    </div>
    <section class="admin-shortcuts" aria-label="Administration métier">
      <a class="panel admin-shortcut" href="/status" data-link><strong>Status système</strong><span>Capture, STT, diarisation, provider, stockage, jobs et reconnaissance.</span></a>
      <a class="panel admin-shortcut" href="/speakers?view=maintenance" data-link><strong>Maintenance speakers</strong><span>Purge legacy contrôlée et historique des corrections.</span></a>
      <a class="panel admin-shortcut" href="/speakers?view=recognition" data-link><strong>Reconnaissance speaker</strong><span>Benchmark, calibration et reindex neural.</span></a>
      <a class="panel admin-shortcut" href="/api-explorer" data-link><strong>Mode expert API</strong><span>${esc(capabilities.count)} opérations du contrat ${esc(API_CATALOG.api_contract_version)}.</span></a>
    </section>
    <section class="admin-overview" aria-label="Contrôles système">
      <article class="panel admin-kpi-panel"><div class="panel__head"><h2>Runtime</h2><span class="badge neutral">GET /status</span></div><div class="panel__body"><pre class="json-view">${adminJson(runtime)}</pre></div></article>
      <article class="panel admin-kpi-panel"><div class="panel__head"><h2>Transcription STT</h2><span class="badge neutral">${esc(stt?.stt_mode || "—")}</span></div><div class="panel__body"><p class="muted">Record-only continue la capture audio mais suspend la transcription. Cela est distinct de Pause/Reprise de la capture.</p><pre class="json-view">${adminJson(stt)}</pre><div class="actions admin-actions"><button class="btn small secondary" id="admin-stt-pause" type="button">Passer en record-only</button><button class="btn small" id="admin-stt-resume" type="button">Reprendre la transcription</button><label class="inline-check"><input id="admin-stt-force" type="checkbox" /> forcer provider</label></div></div></article>
      <article class="panel admin-kpi-panel admin-kpi-panel--wide"><div class="panel__head"><div><h2>Backends STT</h2><p class="muted">Catalogue des backends runtime. Les profils sélectionnables sont pilotés dans Status → STT par <span class="code">model_id</span>. Les moteurs locaux connus incluent Whisper, MOSS et Vosk (<span class="code">local_vosk</span>) lorsqu’ils sont configurés/disponibles.</p></div><span class="badge neutral">${esc(sttBackends?.selected || stt?.backend || "—")}</span></div><div class="panel__body">${sttBackendCatalogView(sttBackends)}</div></article>
      <article class="panel admin-kpi-panel admin-kpi-panel--wide" id="admin-diarization"><div class="panel__head"><div><h2>Diarisation locale</h2><p class="muted">Catalogue read-only. <span class="code">off</span> ou <span class="code">sherpa_onnx</span> se configurent dans <span class="code">speaker.diarization.backend</span>. Les labels speakers natifs du STT ont toujours priorité.</p></div><span class="badge neutral">${esc(diarization?.backend || diarizationBackends?.selected || "—")}</span></div><div class="panel__body"><div class="admin-diarization-summary"><strong>${esc(diarizationBackendName(diarization?.backend || diarizationBackends?.selected))}</strong><span class="badge ${diarization?.required ? "warn" : "neutral"}">${diarization?.required ? "requise" : "best-effort"}</span></div>${diarizationBackendCatalogView(diarizationBackends)}<details><summary>Snapshot runtime</summary><pre class="json-view">${adminJson(diarization)}</pre></details></div></article>
      <article class="panel admin-kpi-panel admin-kpi-panel--wide" id="capture-sources"><div class="panel__head"><div><h2>Sources de capture</h2><p class="muted">Préférences persistantes CCR-025. Une désactivation explicite neutralise la découverte automatique des micros redondants.</p></div><span class="badge neutral">${esc(apiItems(captureSources, "sources").filter(item => item?.effective_enabled).length)} active(s)</span></div><div class="panel__body">${captureSourcesPanel(captureSources)}</div></article>
      <article class="panel admin-kpi-panel admin-kpi-panel--wide"><div class="panel__head"><div><h2>Routage STT hybride</h2><p class="muted">Observation CCR-026. La route est décidée au démarrage de chaque nouveau job ; jamais de migration d'un job running.</p></div><span class="badge ${routing?.mode === "hybrid" ? "success" : "neutral"}">${esc(routing?.mode || "—")}</span></div><div class="panel__body">${sttRoutingSummary(routing)}</div></article>
      <article class="panel admin-kpi-panel"><div class="panel__head"><h2>Métriques</h2><span class="badge neutral">GET /metrics</span></div><div class="panel__body"><pre class="json-view">${adminJson(metrics)}</pre></div></article>
      <article class="panel admin-kpi-panel"><div class="panel__head"><h2>Speaker recognition</h2><span class="badge neutral">${esc(recognition?.backend || "—")}</span></div><div class="panel__body"><pre class="json-view">${adminJson(recognition)}</pre></div></article>
      <article class="panel admin-kpi-panel admin-kpi-panel--wide"><div class="panel__head"><h2>Stockage hot / cold</h2><span class="badge neutral">CCR-024</span></div><div class="panel__body"><div class="storage-tier-list"><div><strong>Hot</strong><span class="code">${esc(storage?.hot_root || storage?.data_root || "—")}</span></div><div><strong>Archive</strong><span class="code">${esc(storage?.archive_root || storage?.retained_audio_path || "—")}</span></div><div><strong>Staging</strong><span class="code">${esc(storage?.retained_audio_staging_path || "—")}</span></div></div><div class="meta"><span>archive_on_close ${storage?.archive_on_close ? "oui" : "non"}</span><span>${esc(formatBytes(storage?.retained_audio_bytes || 0))} audio retenu</span></div><details><summary>Snapshot complet</summary><pre class="json-view">${adminJson(storage)}</pre></details></div></article>
    </section>
    <section class="panel"><div class="panel__head"><div><h2>Console événements</h2><p class="muted">Diagnostic SSE. Les événements métier restent des invalidations, pas une source de données.</p></div></div><div class="panel__body">${renderAdminEventConsole()}</div></section>`;
}

function renderApiExplorer() {
  const operations = API_CATALOG.operations || [];
  const tags = [...new Set(operations.map(operation => operation.tag || "Other"))].sort((a, b) => a.localeCompare(b, "fr"));
  const readCount = operations.filter(operation => operation.method === "GET").length;
  const writeCount = operations.length - readCount;
  return `
    <div class="page-head"><div><a href="/admin" data-link>← Administration</a><h1>Explorateur OpenAPI</h1><p>Mode expert généré exclusivement depuis le contrat OpenAPI embarqué. Il expose ${esc(operations.length)}/${esc(operations.length)} opérations sans inventer d’endpoint.</p></div><div class="actions"><span class="badge success">Contrat ${esc(API_CATALOG.api_contract_version)}</span></div></div>
    <section class="panel admin-catalog-panel"><div class="panel__head"><div><h2>Catalogue exhaustif</h2><div class="meta"><span>${esc(readCount)} lectures</span><span>${esc(writeCount)} mutations</span><span>${esc(operations.length)} opérations</span></div></div></div><div class="panel__body">
      <form class="api-filterbar" id="admin-api-filter" role="search"><div class="field"><label for="admin-api-q">Filtrer</label><input class="input" id="admin-api-q" name="q" placeholder="sessions, speaker, metrics…" /></div><div class="field"><label for="admin-api-method">Méthode</label><select class="select" id="admin-api-method" name="method"><option value="">Toutes</option>${["GET","POST","PATCH","PUT","DELETE"].map(method => `<option value="${method}">${method}</option>`).join("")}</select></div><div class="field"><label for="admin-api-tag">Domaine</label><select class="select" id="admin-api-tag" name="tag"><option value="">Tous</option>${tags.map(tag => `<option value="${esc(tag)}">${esc(tag)}</option>`).join("")}</select></div><div class="actions"><button class="btn secondary" type="reset">Réinitialiser</button></div></form>
      <div class="api-operation-list" id="api-operation-list">${operations.map((operation, index) => renderApiOperation(operation, index)).join("")}</div><div class="empty" id="admin-api-empty" hidden>Aucune opération ne correspond au filtre.</div>
    </div></section>`;
}
function methodClass(method) {
  return ({ GET: "read", POST: "create", PATCH: "update", PUT: "update", DELETE: "delete" })[method] || "neutral";
}

function schemaTypeLabel(schema = {}) {
  const type = schema.type || (schema.properties ? "object" : schema.oneOf ? "oneOf" : "string");
  if (schema.enum?.length) return `${type} · ${schema.enum.join(" | ")}`;
  if (schema.format) return `${type} · ${schema.format}`;
  return type;
}

function parameterDefault(parameter) {
  const schema = parameter.schema || {};
  if (schema.default !== undefined) return String(schema.default);
  if (schema.example !== undefined) return String(schema.example);
  return "";
}

function renderApiParameter(parameter, index) {
  const schema = parameter.schema || {};
  const required = parameter.required || parameter.in === "path";
  const id = `api-param-${index}-${parameter.name}`.replace(/[^a-zA-Z0-9_-]/g, "-");
  const common = `name="param:${esc(parameter.in)}:${esc(parameter.name)}" data-param-name="${esc(parameter.name)}" data-param-in="${esc(parameter.in)}" data-format="${esc(schema.format || "")}" ${required ? "required" : ""}`;
  let control;
  if (schema.enum?.length) {
    control = `<select class="select" id="${id}" ${common}><option value="">${required ? "Choisir…" : "—"}</option>${schema.enum.map(value => `<option value="${esc(value)}" ${String(schema.default) === String(value) ? "selected" : ""}>${esc(value)}</option>`).join("")}</select>`;
  } else if (schema.type === "boolean") {
    const value = parameterDefault(parameter);
    control = `<select class="select" id="${id}" ${common}><option value="">${required ? "Choisir…" : "—"}</option><option value="true" ${value === "true" ? "selected" : ""}>true</option><option value="false" ${value === "false" ? "selected" : ""}>false</option></select>`;
  } else {
    const type = schema.type === "integer" || schema.type === "number" ? "number" : "text";
    const step = schema.type === "integer" ? 'step="1"' : schema.type === "number" ? 'step="any"' : "";
    const min = schema.minimum !== undefined ? `min="${esc(schema.minimum)}"` : "";
    const max = schema.maximum !== undefined ? `max="${esc(schema.maximum)}"` : "";
    control = `<input class="input" id="${id}" type="${type}" ${step} ${min} ${max} value="${esc(parameterDefault(parameter))}" placeholder="${esc(parameter.in === "path" ? parameter.name : "optionnel")}" ${common} />`;
  }
  return `<div class="field api-param"><label for="${id}">${esc(parameter.name)} ${required ? '<span class="required">*</span>' : ""}</label>${control}<small>${esc(parameter.in)} · ${esc(schemaTypeLabel(schema))}${parameter.description ? ` · ${esc(parameter.description)}` : ""}</small></div>`;
}

function renderApiOperation(operation, index) {
  const mutation = operation.method !== "GET";
  const body = operation.request_body;
  const responseCodes = operation.responses?.map(response => response.status).join(", ") || "—";
  const special = operation.event_stream ? '<span class="badge neutral">SSE</span>' : operation.media_response ? '<span class="badge neutral">audio</span>' : "";
  return `<details class="api-operation" data-op-index="${index}" data-method="${esc(operation.method)}" data-tag="${esc(operation.tag || "Other")}" data-search="${esc(`${operation.method} ${operation.path} ${operation.summary} ${operation.tag || ""}`.toLowerCase())}">
    <summary><span class="method-badge ${methodClass(operation.method)}">${esc(operation.method)}</span><code>${esc(operation.path)}</code><span class="api-summary">${esc(operation.summary)}</span>${special}</summary>
    <div class="api-operation__body">
      ${operation.description ? `<p class="muted">${esc(operation.description)}</p>` : ""}
      <div class="meta"><span>Domaine : ${esc(operation.tag || "Other")}</span><span>Réponses : ${esc(responseCodes)}</span><span>ID : ${esc(operation.id)}</span></div>
      ${operation.event_stream ? renderAdminEventConsole() : `<form class="api-operation-form" data-op-index="${index}">
        ${operation.parameters?.length ? `<div class="api-param-grid">${operation.parameters.map((parameter, parameterIndex) => renderApiParameter(parameter, `${index}-${parameterIndex}`)).join("")}</div>` : '<div class="muted">Aucun paramètre.</div>'}
        ${body ? `<div class="field api-body-field"><label for="api-body-${index}">Corps JSON ${body.required ? '<span class="required">*</span>' : ""}</label><textarea class="input api-json-input" id="api-body-${index}" name="request-body" rows="${Math.max(5, Math.min(14, JSON.stringify(body.sample ?? {}, null, 2).split("\n").length + 2))}">${esc(JSON.stringify(body.sample ?? {}, null, 2))}</textarea><small>Schéma issu d’OpenAPI. Ajuster les valeurs avant exécution.</small></div>` : ""}
        ${mutation ? '<div class="alert warn compact-alert"><strong>Mutation d’administration.</strong> Une confirmation sera demandée avant l’appel.</div>' : ""}
        <div class="actions"><button class="btn ${mutation ? "secondary" : ""} api-execute" type="submit">${operation.media_response ? "Charger le média" : mutation ? "Exécuter la mutation" : "Lire"}</button><button class="btn ghost api-clear-result" type="button">Effacer le résultat</button></div>
      </form>`}
      <div class="api-result" id="api-result-${index}" hidden aria-live="polite"></div>
    </div>
  </details>`;
}

function renderAdminEventConsole() {
  const connected = Boolean(state.adminEventSource);
  return `<div class="admin-event-console"><div class="actions"><button class="btn ${connected ? "danger" : "secondary"} admin-event-toggle" type="button">${connected ? "Déconnecter la console SSE" : "Connecter la console SSE"}</button><button class="btn ghost admin-event-clear" type="button">Vider</button></div><pre class="json-view event-log" id="admin-event-log">${esc(state.adminEventLog.length ? state.adminEventLog.join("\n") : "Aucun événement reçu.")}</pre></div>`;
}

function bindAdmin() {
  document.querySelector("#admin-refresh")?.addEventListener("click", () => void refreshRouteInPlace());
  document.querySelector("#admin-stt-pause")?.addEventListener("click", async event => {
    event.currentTarget.disabled = true;
    try { await api.sttPause(); showToast("Transcription suspendue : la capture continue en mode record-only."); void refreshRouteInPlace(); } catch (err) { showToast(err.message, true); event.currentTarget.disabled = false; }
  });
  document.querySelector("#admin-stt-resume")?.addEventListener("click", async event => {
    event.currentTarget.disabled = true;
    const force = Boolean(document.querySelector("#admin-stt-force")?.checked);
    try { await api.sttResume(force); showToast("Transcription STT reprise."); void refreshRouteInPlace(); } catch (err) { showToast(err.message, true); event.currentTarget.disabled = false; }
  });
  document.querySelectorAll(".capture-source-preference").forEach(button => button.addEventListener("click", async event => {
    const key = String(event.currentTarget.dataset.key || "");
    const enabled = event.currentTarget.dataset.enabled === "true";
    if (!key || !hasOperation("PATCH", CONTRACT_PATHS.captureSourcePreferences)) return;
    event.currentTarget.disabled = true;
    try {
      await api.updateCaptureSourcePreferences([{ key, enabled }]);
      showToast(`${enabled ? "Source activée" : "Source désactivée"} explicitement.`);
      void refreshRouteInPlace();
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      event.currentTarget.disabled = false;
    }
  }));
    document.querySelectorAll(".admin-event-toggle").forEach(button => button.addEventListener("click", () => state.adminEventSource ? stopAdminEvents({ refresh: true }) : startAdminEvents()));
  document.querySelectorAll(".admin-event-clear").forEach(button => button.addEventListener("click", () => { state.adminEventLog = []; refreshAdminEventLog(); }));
}

function bindApiExplorer() {
  const filterForm = document.querySelector("#admin-api-filter");
  const applyFilter = () => {
    const q = String(document.querySelector("#admin-api-q")?.value || "").trim().toLowerCase();
    const method = String(document.querySelector("#admin-api-method")?.value || "");
    const tag = String(document.querySelector("#admin-api-tag")?.value || "");
    let visible = 0;
    document.querySelectorAll(".api-operation").forEach(card => {
      const show = (!q || card.dataset.search?.includes(q)) && (!method || card.dataset.method === method) && (!tag || card.dataset.tag === tag);
      card.hidden = !show;
      if (show) visible += 1;
    });
    const emptyNode = document.querySelector("#admin-api-empty");
    if (emptyNode) emptyNode.hidden = visible !== 0;
  };
  filterForm?.addEventListener("input", applyFilter);
  filterForm?.addEventListener("reset", () => setTimeout(applyFilter, 0));
  document.querySelectorAll(".api-operation-form").forEach(form => form.addEventListener("submit", executeAdminOperation));
  document.querySelectorAll(".api-clear-result").forEach(button => button.addEventListener("click", event => {
    const form = event.currentTarget.closest(".api-operation-form");
    const index = form?.dataset.opIndex;
    const result = document.querySelector(`#api-result-${index}`);
    if (result) { result.hidden = true; result.innerHTML = ""; }
  }));
}

function buildAdminRequest(operation, form) {
  let path = operation.path;
  const search = new URLSearchParams();
  const headers = new Headers();
  for (const parameter of operation.parameters || []) {
    const field = [...form.elements].find(element => element.dataset?.paramName === parameter.name && element.dataset?.paramIn === parameter.in);
    let value = field?.value ?? "";
    if (value === "") {
      if (parameter.required || parameter.in === "path") throw new Error(`Paramètre requis : ${parameter.name}`);
      continue;
    }
    if (parameter.schema?.format === "date-time" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) value = new Date(value).toISOString();
    if (parameter.in === "path") path = path.replace(`{${parameter.name}}`, encodeURIComponent(value));
    else if (parameter.in === "query") search.set(parameter.name, value);
    else if (parameter.in === "header") headers.set(parameter.name, value);
  }
  if (/\{[^}]+\}/.test(path)) throw new Error("Tous les paramètres de chemin doivent être renseignés.");
  const queryString = search.toString();
  if (queryString) path += `?${queryString}`;
  let body;
  if (operation.request_body) {
    const text = form.elements.namedItem("request-body")?.value?.trim() || "";
    if (!text && operation.request_body.required) throw new Error("Le corps JSON est requis.");
    if (text) {
      JSON.parse(text);
      body = text;
      headers.set("Content-Type", "application/json");
    }
  }
  return { path, init: { method: operation.method, headers, body } };
}

async function adminRequest(path, init) {
  if (!path.startsWith("/api/v1/")) throw new Error(`Chemin API refusé: ${path}`);
  const headers = new Headers(init.headers || {});
  if (!headers.has("Accept")) headers.set("Accept", "application/json, audio/*, text/plain;q=0.8, */*;q=0.5");
  const started = performance.now();
  const response = await fetch(path, { ...init, headers });
  const elapsedMs = Math.round(performance.now() - started);
  const requestId = response.headers.get("X-Request-ID") || undefined;
  const contentType = response.headers.get("content-type") || "";
  if (!response.ok) {
    const text = await response.text();
    let payload = null;
    try { payload = text ? JSON.parse(text) : null; } catch {}
    throw new AmbientApiError(payload?.error?.message || text || `Erreur HTTP ${response.status}`, {
      code: payload?.error?.code || "http_error",
      requestId: payload?.error?.request_id || requestId,
      details: payload?.error?.details,
      status: response.status,
    });
  }
  if (response.status === 204) return { status: response.status, requestId, elapsedMs, contentType, kind: "empty", body: null };
  if (contentType.includes("application/json")) return { status: response.status, requestId, elapsedMs, contentType, kind: "json", body: await response.json() };
  if (contentType.startsWith("audio/") || contentType.includes("octet-stream")) {
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    state.adminBlobUrls.push(url);
    return { status: response.status, requestId, elapsedMs, contentType, kind: "audio", body: { size: blob.size, type: blob.type || contentType }, url };
  }
  return { status: response.status, requestId, elapsedMs, contentType, kind: "text", body: await response.text() };
}

async function executeAdminOperation(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const index = Number(form.dataset.opIndex);
  const operation = API_CATALOG.operations[index];
  const resultNode = document.querySelector(`#api-result-${index}`);
  const submit = form.querySelector(".api-execute");
  if (!operation || !resultNode) return;
  try {
    const request = buildAdminRequest(operation, form);
    if (operation.method !== "GET" && !await confirmAction({ title: "Mutation API", message: `Exécuter ${operation.method} ${request.path} ?`, details: "Cette action peut modifier l’état d’Ambient Transcriber.", confirmLabel: "Exécuter" })) return;
    submit.disabled = true;
    resultNode.hidden = false;
    resultNode.innerHTML = '<div class="loading">Appel en cours…</div>';
    const result = await adminRequest(request.path, request.init);
    resultNode.innerHTML = renderAdminResult(result, operation);
    if (operation.path === "/api/v1/control/pause" || operation.path === "/api/v1/control/resume") {
      await refreshCaptureState?.({ silent: true });
    }
  } catch (err) {
    resultNode.hidden = false;
    resultNode.innerHTML = errorBox(err, `Échec ${operation.method} ${operation.path}`);
  } finally {
    submit.disabled = false;
  }
}

function renderAdminResult(result, operation) {
  const meta = `<div class="meta api-result-meta"><span>HTTP ${esc(result.status)}</span><span>${esc(result.elapsedMs)} ms</span><span>${esc(result.contentType || "sans content-type")}</span>${result.requestId ? `<span>request_id ${esc(result.requestId)}</span>` : ""}</div>`;
  if (result.kind === "audio") return `${meta}<div class="audio-result"><audio controls src="${esc(result.url)}"></audio><span>${esc(result.body.size)} octets</span></div>`;
  if (result.kind === "empty") return `${meta}<div class="empty">Réponse sans contenu.</div>`;
  if (result.kind === "json") return `${meta}<pre class="json-view">${adminJson(result.body)}</pre>`;
  return `${meta}<pre class="json-view">${esc(result.body || "")}</pre>`;
}

function startAdminEvents() {
  stopAdminEvents();
  const source = new EventSource("/api/v1/events");
  state.adminEventSource = source;
  pushAdminEvent("connexion", "Ouverture du flux SSE…");
  source.onopen = () => pushAdminEvent("open", "Flux connecté");
  source.onerror = () => pushAdminEvent("error", "Flux interrompu ou en reconnexion");
  const knownEvents = ["ready", "sessions.changed", "transcript.changed", "speakers.changed"];
  for (const type of knownEvents) source.addEventListener(type, event => pushAdminEvent(type, event.data || ""));
  document.querySelectorAll(".admin-event-toggle").forEach(button => { button.textContent = "Déconnecter la console SSE"; button.classList.add("danger"); });
}

function stopAdminEvents({ refresh = false } = {}) {
  state.adminEventSource?.close();
  state.adminEventSource = null;
  if (refresh && route().name === "admin") {
    document.querySelectorAll(".admin-event-toggle").forEach(button => { button.textContent = "Connecter la console SSE"; button.classList.remove("danger"); });
    pushAdminEvent("close", "Flux fermé par l’utilisateur");
  }
}

function pushAdminEvent(type, data) {
  const timestamp = new Date().toLocaleTimeString("fr-FR");
  state.adminEventLog.push(`${timestamp}  ${type}${data ? `  ${data}` : ""}`);
  if (state.adminEventLog.length > 200) state.adminEventLog.splice(0, state.adminEventLog.length - 200);
  refreshAdminEventLog();
}

function refreshAdminEventLog() {
  const log = document.querySelector("#admin-event-log");
  if (log) {
    log.textContent = state.adminEventLog.length ? state.adminEventLog.join("\n") : "Aucun événement reçu.";
    log.scrollTop = log.scrollHeight;
  }
}

  return {
    renderAdmin,
    renderApiExplorer,
    bindAdmin,
    bindApiExplorer,
    stopAdminEvents,
  };
}
