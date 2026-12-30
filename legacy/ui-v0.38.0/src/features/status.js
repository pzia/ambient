
export const BATCH_STATUS_VALUES = Object.freeze(["pending", "running", "cancelling", "completed", "cancelled", "failed"]);
export const DEFAULT_BATCH_STATUS_VALUES = Object.freeze(["pending", "running"]);

export function batchStatusFiltersFromSearch(search = "") {
  const params = new URLSearchParams(search || "");
  const raw = String(params.get("batch_status") ?? "").trim().toLowerCase();
  if (!raw) return new Set(DEFAULT_BATCH_STATUS_VALUES);
  if (raw === "all") return new Set(BATCH_STATUS_VALUES);
  if (raw === "none") return new Set();
  const values = raw.split(",").map(value => value.trim()).filter(value => BATCH_STATUS_VALUES.includes(value));
  return values.length ? new Set(values) : new Set(DEFAULT_BATCH_STATUS_VALUES);
}

export function batchStatusFilterParam(filters) {
  const selected = filters instanceof Set ? filters : new Set(DEFAULT_BATCH_STATUS_VALUES);
  const ordered = BATCH_STATUS_VALUES.filter(status => selected.has(status));
  if (ordered.length === BATCH_STATUS_VALUES.length) return "all";
  if (!ordered.length) return "none";
  if (ordered.length === DEFAULT_BATCH_STATUS_VALUES.length && DEFAULT_BATCH_STATUS_VALUES.every(status => selected.has(status))) return null;
  return ordered.join(",");
}

/**
 * Dashboard Status et présentateurs système partagés avec Administration.
 *
 * Les dépendances runtime sont injectées par app.js afin de garder ce module
 * indépendant du boot de l'application et simple à tester/extraire davantage.
 */
export function createStatusFeature({
  api,
  state,
  hasOperation,
  esc,
  route,
  showToast,
  confirmAction,
  refreshRouteInPlace,
  apiItems,
  adminSettled,
  CONTRACT_PATHS,
  fmtDate,
  fmtDuration,
  formatBytes,
  UI,
}) {

function statusBooleanLabel(value, yes = "OK", no = "Attention") {
  return value ? `<span class="badge success">${esc(yes)}</span>` : `<span class="badge warn">${esc(no)}</span>`;
}

function providerBlockSummary(health, stt, metrics) {
  const block = health?.provider_block || stt?.provider_block || (Array.isArray(metrics?.provider_blocks) ? metrics.provider_blocks[0] : null);
  if (!block) return { tone: "success", title: "Aucun blocage provider", detail: "Aucun provider_block actif n’est signalé." };
  const reason = block.reason || block.code || block.type || "blocage actif";
  return { tone: "warn", title: `Provider bloqué : ${reason}`, detail: block.message || block.detail || block.until || block.resets_at || "Blocage provider actif." };
}

function sttBackendName(id) {
  return ({ provider: "Provider distant", local_whisper: "Whisper local", local_moss: "MOSS local", local_vosk: "Vosk" })[id] || id || "—";
}

function sttCapabilityTags(capabilities = {}) {
  const labels = [
    ["timestamps", "timestamps"],
    ["word_timestamps", "mots horodatés"],
    ["diarization", "diarisation"],
    ["language_detection", "langue"],
    ["streaming", "streaming"],
    ["hotwords", "hotwords"],
  ];
  return labels.filter(([key]) => capabilities?.[key]).map(([, label]) => `<span class="badge neutral">${esc(label)}</span>`).join("") || `<span class="muted">Aucune capacité déclarée</span>`;
}

function sttBackendCatalogView(catalog) {
  const items = apiItems(catalog, "items");
  if (!items.length) return `<p class="muted">Catalogue STT indisponible.</p>`;
  return `<div class="stt-backend-list">${items.map(item => {
    const selected = Boolean(item.selected) || item.id === catalog?.selected;
    const ready = item.ready ?? item.available ?? item.configured;
    const runtime = item.runtime || item.provider || "—";
    return `<article class="stt-backend-card${selected ? " is-selected" : ""}"><div class="stt-backend-card__head"><div><strong>${esc(sttBackendName(item.id))}</strong><span class="muted">${esc(item.id || "—")}</span></div><span class="badge ${selected ? "success" : "neutral"}">${selected ? "actif" : "disponible"}</span></div><div class="meta"><span>${esc(item.model || item.model_path || "modèle non précisé")}</span><span>runtime ${esc(runtime)}</span><span>${item.configured ? "configuré" : "non configuré"}</span><span>${ready === true ? "prêt" : ready === false ? "non prêt" : "état inconnu"}</span>${item.device ? `<span>${esc(item.device)}</span>` : ""}${item.threads != null ? `<span>${esc(item.threads)} thread(s)</span>` : ""}${item.last_duration_ms != null ? `<span>dernier traitement ${esc(item.last_duration_ms)} ms</span>` : ""}</div>${item.binary ? `<div class="muted code-path">${esc(item.binary)}</div>` : ""}<div class="capability-tags">${sttCapabilityTags(item.capabilities)}</div>${item.last_error ? `<div class="alert error compact-alert"><strong>Dernière erreur</strong><span>${esc(item.last_error)}</span></div>` : ""}</article>`;
  }).join("")}</div>`;
}

function sttScopeLabel(scope) {
  return scope === "batch" ? "Batch offline" : "Live";
}

function sttSelectionScopePanel(scope, selection, catalog) {
  const state = selection?.[scope] || {};
  const items = apiItems(catalog, "items").filter(item => Array.isArray(item?.scopes) && item.scopes.includes(scope));
  const activeId = state.model_id ?? catalog?.active?.[scope] ?? null;
  const active = items.find(item => item?.id === activeId) || null;
  const cards = items.map(item => {
    const isActive = item?.id === activeId || Boolean(item?.active?.[scope]);
    const selectable = item?.selectable === true;
    const ready = item?.ready ?? item?.available ?? item?.configured;
    return `<article class="stt-selection-card${isActive ? " is-selected" : ""}">
      <div class="stt-selection-card__head">
        <div><strong>${esc(item?.display_name || item?.id || "Profil STT")}</strong><span class="muted code">${esc(item?.id || "—")}</span></div>
        <div class="actions"><span class="badge ${isActive ? "success" : selectable ? "neutral" : "warn"}">${isActive ? "actif" : selectable ? "sélectionnable" : "indisponible"}</span></div>
      </div>
      <div class="meta">
        <span>${esc(sttBackendName(item?.backend))}</span>
        <span>${esc(item?.model || "modèle non précisé")}</span>
        ${item?.language ? `<span>langue ${esc(item.language)}</span>` : ""}
        <span>${ready === true ? "prêt" : ready === false ? "non prêt" : "état inconnu"}</span>
        ${item?.source ? `<span>${esc(item.source)}</span>` : ""}
      </div>
      ${selectable && !isActive ? `<button class="btn small secondary select-stt-model" type="button" data-scope="${esc(scope)}" data-model-id="${esc(item.id)}" data-display-name="${esc(item.display_name || item.id)}">Utiliser pour ${esc(sttScopeLabel(scope).toLowerCase())}</button>` : ""}
    </article>`;
  }).join("");
  const currentLabel = active?.display_name || activeId || state.model || "—";
  return `<article class="panel stt-selection-panel"><div class="panel__head"><div><h2>STT ${esc(sttScopeLabel(scope))}</h2><p class="muted">Sélection indépendante · CCR-036.</p></div><span class="badge ${activeId ? "success" : "neutral"}">${esc(currentLabel)}</span></div><div class="panel__body">
    ${statusKv([
      ["Profil actif", currentLabel],
      ["Backend", state.backend || active?.backend || "—"],
      ["Modèle", state.model || active?.model || "—"],
      ["Provider", state.provider || active?.provider || "—"],
    ])}
    <div class="stt-selection-list">${cards || `<p class="muted">Aucun profil ${esc(scope)} publié par le backend.</p>`}</div>
  </div></article>`;
}

function sttSelectionView(selection, catalog) {
  if (!selection || selection?.error || !catalog || catalog?.error) {
    return `<article class="panel"><div class="panel__head"><div><h2>Sélection STT</h2><p class="muted">API 1.19 · CCR-036.</p></div><span class="badge neutral">indisponible</span></div><div class="panel__body"><p class="muted">Le catalogue ou l’état de sélection STT n’est pas disponible.</p></div></article>`;
  }
  return `${selection.restart_required ? `<div class="alert warn"><strong>Restart des services requis</strong><span>La sélection persistée diffère encore du runtime d’au moins un processus. Redémarrer les composants concernés puis rafraîchir Status.</span></div>` : ""}
    <section class="status-layout status-layout--stt">
      ${sttSelectionScopePanel("live", selection, catalog)}
      ${sttSelectionScopePanel("batch", selection, catalog)}
    </section>`;
}

function diarizationBackendName(id) {
  return ({ off: "Diarisation désactivée", sherpa_onnx: "sherpa-onnx local" })[id] || id || "—";
}

function diarizationCapabilityTags(capabilities = {}) {
  const labels = [
    ["offline", "offline"],
    ["speaker_intervals", "intervalles speakers"],
    ["confidence", "confiance"],
  ];
  return labels.filter(([key]) => capabilities?.[key]).map(([, label]) => `<span class="badge neutral">${esc(label)}</span>`).join("") || `<span class="muted">Aucune capacité déclarée</span>`;
}

function diarizationBackendCatalogView(catalog) {
  const items = apiItems(catalog, "items");
  if (!items.length) return `<p class="muted">Catalogue de diarisation indisponible.</p>`;
  return `<div class="stt-backend-list">${items.map(item => {
    const selected = Boolean(item.selected) || item.id === catalog?.selected;
    const ready = item.id === "off" ? true : (item.ready ?? item.available ?? item.configured);
    return `<article class="stt-backend-card${selected ? " is-selected" : ""}"><div class="stt-backend-card__head"><div><strong>${esc(diarizationBackendName(item.id))}</strong><span class="muted">${esc(item.id || "—")}</span></div><span class="badge ${selected ? "success" : "neutral"}">${selected ? "sélectionné" : "disponible"}</span></div><div class="meta"><span>${item.configured ? "configuré" : "non configuré"}</span><span>${ready === true ? "prêt" : ready === false ? "non prêt" : "état inconnu"}</span>${item.required != null ? `<span>${item.required ? "requis" : "best-effort"}</span>` : ""}${item.cluster_threshold != null ? `<span>seuil ${esc(item.cluster_threshold)}</span>` : ""}${item.num_clusters != null ? `<span>${Number(item.num_clusters) === 0 ? "clusters auto" : `${esc(item.num_clusters)} clusters`}</span>` : ""}${item.last_duration_ms != null ? `<span>dernier traitement ${esc(item.last_duration_ms)} ms</span>` : ""}</div>${item.binary ? `<div class="muted code-path">${esc(item.binary)}</div>` : ""}${item.segmentation_model || item.embedding_model ? `<div class="meta"><span>segmentation ${esc(item.segmentation_model || "—")}</span><span>embedding ${esc(item.embedding_model || "—")}</span></div>` : ""}<div class="capability-tags">${diarizationCapabilityTags(item.capabilities)}</div>${item.last_error ? `<div class="alert error compact-alert"><strong>Dernière erreur</strong><span>${esc(item.last_error)}</span></div>` : ""}</article>`;
  }).join("")}</div>`;
}


function captureSourceLabel(source) {
  return source?.device_label || source?.endpoint_name || source?.device_key || source?.key || "Source audio";
}

function captureSourcePreferenceLabel(source) {
  if (source?.preference === true) return "activée explicitement";
  if (source?.preference === false) return "désactivée explicitement";
  return source?.default ? "auto · source par défaut" : "auto";
}

function captureSourcesPanel(inventory) {
  const items = apiItems(inventory, "sources");
  if (!items.length) return `<p class="muted">Aucune source de capture exposée par le backend.</p>`;
  return `<div class="capture-source-list">${items.map(source => {
    const enabled = Boolean(source?.effective_enabled);
    const explicit = source?.preference === true || source?.preference === false;
    return `<article class="capture-source-row" data-source-key="${esc(source?.key || "")}">
      <div class="capture-source-main">
        <strong>${esc(captureSourceLabel(source))}</strong>
        <div class="meta"><span>${esc(source?.direction || "—")}</span><span>${esc(source?.kind || "—")}</span>${source?.default ? `<span class="badge neutral">PipeWire défaut</span>` : ""}<span class="badge ${enabled ? "success" : "neutral"}">${enabled ? "capturée" : "ignorée"}</span></div>
        <small class="muted">${esc(captureSourcePreferenceLabel(source))} · <span class="code">${esc(source?.key || "—")}</span></small>
      </div>
      <div class="actions">
        <button class="btn small ${source?.preference === true ? "" : "secondary"} capture-source-preference" type="button" data-key="${esc(source?.key || "")}" data-enabled="true" ${source?.preference === true ? "disabled" : ""}>Activer</button>
        <button class="btn small ${source?.preference === false ? "danger" : "ghost"} capture-source-preference" type="button" data-key="${esc(source?.key || "")}" data-enabled="false" ${source?.preference === false ? "disabled" : ""}>Désactiver</button>
      </div>
    </article>`;
  }).join("")}</div><p class="muted">Une préférence explicite prime sur la découverte automatique. API 1.14 ne publie pas d'opération pour revenir explicitement à <span class="code">null/auto</span> : l'UI n'invente donc pas cette mutation.</p>`;
}

function statusKeyLabel(key) {
  const labels = {
    offload_after_audio_seconds: "Délestage après audio en attente",
    offload_after_oldest_seconds: "Délestage après âge du plus ancien",
    recover_below_audio_seconds: "Retour local sous",
    max_overflow_concurrency: "Concurrence provider max",
    pending_chunks: "Chunks en attente",
    running_chunks: "Chunks en cours",
    pending_audio_seconds: "Audio en attente",
    running_audio_seconds: "Audio en cours",
    work_audio_seconds: "Audio total de travail",
    oldest_pending_age_seconds: "Âge du plus ancien",
    oldest_pending_at: "Plus ancien en attente",
    max_avg_word_probability: "Probabilité moyenne max des mots",
    min_no_speech_probability: "Probabilité minimale de non-parole",
    max_avg_logprob: "Log-probabilité moyenne max",
    max_speech_ratio: "Ratio de parole max",
    avg_word_probability: "Probabilité moyenne des mots",
    no_speech_probability: "Probabilité de non-parole",
    no_speech_prob: "Probabilité de non-parole",
    avg_logprob: "Log-probabilité moyenne",
    speech_ratio: "Ratio de parole",
    rms: "Niveau RMS",
    high_no_speech_probability: "Non-parole élevée",
    low_vad_speech_ratio: "Ratio VAD parole faible",
    low_avg_word_probability: "Probabilité des mots faible",
    low_avg_logprob: "Log-probabilité faible",
    low_rms: "Niveau audio faible",
  };
  return labels[key] || String(key || "").replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
}

function statusScalarValue(key, value) {
  if (value == null || value === "") return "—";
  if (typeof value === "boolean") return value ? "oui" : "non";
  if (key.endsWith("_seconds") && Number.isFinite(Number(value))) return `${Number(value).toFixed(Number(value) < 10 ? 1 : 0)} s`;
  if (key.endsWith("_bytes") && Number.isFinite(Number(value))) return formatBytes(value);
  if (key.endsWith("_at")) return fmtDate(value, { timeStyle: "short" });
  return String(value);
}

function statusKv(entries, className = "") {
  const rows = entries.filter(([, value]) => value != null && value !== "");
  if (!rows.length) return `<p class="muted">Information indisponible.</p>`;
  return `<dl class="status-kv ${esc(className)}">${rows.map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`;
}

function statusObjectKv(object, { exclude = [] } = {}) {
  const entries = Object.entries(object || {}).filter(([key, value]) => !exclude.includes(key) && ["string", "number", "boolean"].includes(typeof value));
  return statusKv(entries.map(([key, value]) => [statusKeyLabel(key), statusScalarValue(key, value)]));
}

function sttRoutingSummary(routing) {
  if (!routing || routing?.error) return `<p class="muted">État de routage indisponible.</p>`;
  const backlog = routing.backlog || {};
  const thresholds = routing.thresholds || {};
  return `<div class="routing-summary">
    <div class="status-main-value">${esc(routing.active_route || "—")}</div>
    <div class="meta"><span>mode ${esc(routing.mode || "—")}</span>${routing.reason ? `<span>${esc(routing.reason)}</span>` : ""}<span>${esc(statusScalarValue("work_audio_seconds", backlog.work_audio_seconds ?? backlog.pending_audio_seconds ?? 0))} de travail audio</span><span>${esc(backlog.pending_chunks ?? 0)} pending</span><span>${esc(backlog.running_chunks ?? 0)} running</span></div>
    ${Object.keys(thresholds).length ? `<div class="status-subsection"><h3>Seuils</h3>${statusObjectKv(thresholds)}</div>` : ""}
    <p class="muted">Le routage s'applique uniquement aux nouveaux jobs. Un job déjà lancé ne change jamais de moteur.</p>
  </div>`;
}

function routingPercent(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return `${new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(Number(value))} %`;
}

function routingReasonLabel(reason) {
  const labels = {
    "fixed": "Route fixe / locale",
    "backlog-threshold": "Seuil de backlog dépassé",
    "backlog-recovered": "Backlog revenu sous le seuil",
    "provider-blocked": "Provider indisponible ou quota bloqué",
  };
  return labels[reason] || String(reason || "—").replaceAll("-", " ");
}

function routingStatsCountList(values) {
  const entries = Object.entries(values || {}).sort((a, b) => Number(b[1] || 0) - Number(a[1] || 0));
  if (!entries.length) return `<p class="muted">Aucune cause enregistrée.</p>`;
  return `<div class="routing-stats-reasons">${entries.map(([key, count]) => `<div><span>${esc(routingReasonLabel(key))}</span><strong>${esc(count)}</strong></div>`).join("")}</div>`;
}

function routingStatsRecentList(stats, limit = 8) {
  const recent = Array.isArray(stats?.recent) ? stats.recent.slice(0, limit) : [];
  if (!recent.length) return `<p class="muted">Aucune décision récente dans cette fenêtre.</p>`;
  return `<div class="routing-stats-recent">${recent.map(event => `<article class="routing-stats-event"><div class="routing-stats-event__head"><strong>${esc(fmtDate(event.occurred_at, { timeStyle: "short" }))}</strong><span class="badge ${String(event.route || "").includes("overflow") ? "warn" : "neutral"}">${esc(event.route || "—")}</span></div><div class="meta"><span>${esc(routingReasonLabel(event.reason))}</span>${event.engine ? `<span>${esc(event.engine)}</span>` : ""}<span>${esc(statusScalarValue("audio_seconds", event.audio_seconds ?? 0))}</span>${event.words != null ? `<span>${esc(event.words)} mots</span>` : ""}${event.latency_ms != null ? `<span>${esc(Math.round(Number(event.latency_ms)))} ms</span>` : ""}${event.realtime_factor != null ? `<span>RTF ${esc(Number(event.realtime_factor).toFixed(3))}</span>` : ""}${event.session_id != null ? `<span>session #${esc(event.session_id)}</span>` : ""}</div></article>`).join("")}</div>`;
}

function routingStatsShares(stats) {
  const totalAudio = Number(stats?.total?.audio_seconds || 0);
  const localAudio = Number(stats?.local?.audio_seconds || 0);
  const overflowAudio = Number(stats?.overflow?.audio_seconds || 0);
  const otherAudio = Number(stats?.other?.audio_seconds || 0);
  const share = value => totalAudio > 0 ? Math.max(0, Math.min(100, (value / totalAudio) * 100)) : 0;
  return { local: share(localAudio), overflow: share(overflowAudio), other: share(otherAudio) };
}

function routingStatsCoverageNotice(stats) {
  const coverage = stats?.text_metrics || {};
  if (coverage.complete) return `<p class="muted routing-coverage-note">Métriques texte complètes sur ${esc(coverage.coverage_chunks ?? stats?.total?.text_metric_chunks ?? 0)} chunk(s).</p>`;
  if (coverage.coverage_percent != null) return `<div class="alert warn compact-alert"><strong>Couverture texte partielle</strong><span>Le pourcentage de texte API couvre ${esc(routingPercent(coverage.coverage_percent))} des chunks disposant de compteurs texte. Il n’est pas présenté comme exhaustif.</span></div>`;
  return `<div class="alert warn compact-alert"><strong>Couverture texte inconnue</strong><span>Les anciennes décisions ne disposent pas toutes des compteurs mots/caractères.</span></div>`;
}

function sttRoutingStatsPanel(stats) {
  if (!stats || stats?.error) return `<article class="panel routing-stats-panel"><div class="panel__head"><div><h2>Répartition historique STT</h2><p class="muted">CCR-029 · routage réellement observé.</p></div><span class="badge neutral">Indisponible</span></div><div class="panel__body"><p class="muted">Les statistiques persistantes de routage ne sont pas disponibles.</p></div></article>`;
  const pct = stats.percentages || {};
  const shares = routingStatsShares(stats);
  const textLabel = stats.text_metrics?.complete ? routingPercent(pct.overflow_words) : `${routingPercent(pct.overflow_words)} · couverture ${routingPercent(stats.text_metrics?.coverage_percent)}`;
  const providerLabel = stats.overflow_provider || "provider";
  return `<article class="panel routing-stats-panel"><div class="panel__head"><div><h2>Répartition historique STT</h2><p class="muted">Part réellement traitée localement ou déportée vers le provider. La jauge principale est basée sur les secondes audio.</p></div><span class="badge ${stats.mode === "hybrid" ? "success" : "neutral"}">${esc(stats.mode || "—")}</span></div><div class="panel__body">
    <div class="routing-share-summary"><div class="routing-share-label"><strong>Local ${esc(routingPercent(shares.local))}</strong><span>API overflow ${esc(routingPercent(pct.overflow_audio))}</span></div><div class="routing-share-bar" role="img" aria-label="Répartition audio local ${esc(routingPercent(shares.local))}, API overflow ${esc(routingPercent(pct.overflow_audio))}"><span class="routing-share-local" style="width:${shares.local.toFixed(3)}%"></span><span class="routing-share-overflow" style="width:${shares.overflow.toFixed(3)}%"></span><span class="routing-share-other" style="width:${shares.other.toFixed(3)}%"></span></div></div>
    <div class="status-queue-metrics"><div><strong>${esc(routingPercent(shares.local))}</strong><span>audio local</span></div><div><strong>${esc(routingPercent(pct.overflow_audio))}</strong><span>audio ${esc(providerLabel)}</span></div><div><strong>${esc(textLabel)}</strong><span>mots via API</span></div><div><strong>${esc(routingPercent(pct.overflow_chunks))}</strong><span>chunks via API</span></div></div>
    ${routingStatsCoverageNotice(stats)}
    <div class="routing-bucket-grid"><section><h3>Local</h3>${statusKv([["Audio", statusScalarValue("audio_seconds", stats.local?.audio_seconds ?? 0)],["Chunks", stats.local?.chunks ?? 0],["Mots", stats.local?.words ?? 0],["Latence moyenne", stats.local?.avg_latency_ms != null ? `${Math.round(Number(stats.local.avg_latency_ms))} ms` : "—"],["RTF", stats.local?.realtime_factor != null ? Number(stats.local.realtime_factor).toFixed(3) : "—"]])}</section><section><h3>${esc(providerLabel)}</h3>${statusKv([["Audio", statusScalarValue("audio_seconds", stats.overflow?.audio_seconds ?? 0)],["Chunks", stats.overflow?.chunks ?? 0],["Mots", stats.overflow?.words ?? 0],["Latence moyenne", stats.overflow?.avg_latency_ms != null ? `${Math.round(Number(stats.overflow.avg_latency_ms))} ms` : "—"],["RTF", stats.overflow?.realtime_factor != null ? Number(stats.overflow.realtime_factor).toFixed(3) : "—"]])}</section></div>
    <div class="guard-grid routing-stats-details"><section><h3>Causes de délestage</h3>${routingStatsCountList(stats.overflow_reasons)}</section><section><h3>Transitions</h3>${statusKv([["Vers API overflow", stats.transitions?.to_overflow ?? 0],["Retours local", stats.transitions?.to_local ?? 0]])}</section></div>
    <div class="status-subsection"><h3>Décisions récentes</h3>${routingStatsRecentList(stats)}</div>
  </div></article>`;
}

function sessionRoutingStatsSummary(stats) {
  if (!stats || stats?.error) return "";
  const pct = stats.percentages || {};
  const shares = routingStatsShares(stats);
  const coverage = stats.text_metrics || {};
  const textValue = pct.overflow_words == null ? "—" : routingPercent(pct.overflow_words);
  return `<div class="audio-routing-stats-box"><div class="actions"><div><strong>Routage STT de cette session</strong><p class="muted">Répartition persistante des chunks réellement transcrits, pas seulement la route active actuelle.</p></div><span class="badge ${stats.mode === "hybrid" ? "success" : "neutral"}">${esc(stats.mode || "—")}</span></div><div class="routing-share-summary compact"><div class="routing-share-label"><strong>Local ${esc(routingPercent(shares.local))}</strong><span>API ${esc(routingPercent(pct.overflow_audio))}</span></div><div class="routing-share-bar"><span class="routing-share-local" style="width:${shares.local.toFixed(3)}%"></span><span class="routing-share-overflow" style="width:${shares.overflow.toFixed(3)}%"></span><span class="routing-share-other" style="width:${shares.other.toFixed(3)}%"></span></div></div><div class="meta"><span>${esc(statusScalarValue("audio_seconds", stats.local?.audio_seconds ?? 0))} local</span><span>${esc(statusScalarValue("audio_seconds", stats.overflow?.audio_seconds ?? 0))} API</span><span>texte API ${esc(textValue)}${coverage.complete ? "" : coverage.coverage_percent != null ? ` (couverture ${esc(routingPercent(coverage.coverage_percent))})` : " (couverture partielle)"}</span><span>${esc(stats.transitions?.to_overflow ?? 0)} bascule(s) API</span><span>${esc(stats.transitions?.to_local ?? 0)} retour(s) local</span></div></div>`;
}

function statusTabs(active) {
  const tabs = [
    ["overview", "Vue d’ensemble"],
    ["processing", "Traitement"],
    ...(hasOperation("GET", CONTRACT_PATHS.sttSelection) && hasOperation("GET", CONTRACT_PATHS.sttModels) ? [["stt", "STT"]] : []),
    ...(hasOperation("GET", CONTRACT_PATHS.batchStatus) ? [["batch", "Batch"]] : []),
    ["capture", "Capture & audio"],
    ["system", "Système"],
  ];
  const batchFilter = batchStatusFilterParam(state.batchStatusFilters);
  return `<nav class="section-tabs status-tabs" aria-label="Sections Status">${tabs.map(([value, label]) => {
    const params = new URLSearchParams({ view: value });
    if (value === "batch" && batchFilter) params.set("batch_status", batchFilter);
    const query = params.toString().replace(/%2C/gi, ",");
    return `<a href="/status?${query}" data-link ${active === value ? 'aria-current="page"' : ""}>${esc(label)}</a>`;
  }).join("")}</nav>`;
}

function statusQuotaRows(quotas) {
  if (!quotas.length) return `<p class="muted">Aucune information de quota fournie par le backend.</p>`;
  return `<div class="status-table-list">${quotas.map(q => `<article class="status-table-row"><div><strong>${esc(q.provider_name || "provider")} · ${esc(q.service || "service")}</strong><span class="badge ${q.status === "ok" ? "success" : q.status === "unknown" ? "neutral" : "warn"}">${esc(q.status || "unknown")}</span></div><div class="meta"><span>utilisé ${esc(q.used ?? "—")}${q.unit ? ` ${esc(q.unit)}` : ""}</span><span>limite ${esc(q.limit ?? "—")}${q.unit ? ` ${esc(q.unit)}` : ""}</span><span>restant ${esc(q.remaining ?? "—")}${q.unit ? ` ${esc(q.unit)}` : ""}</span>${q.resets_at ? `<span>reset ${esc(fmtDate(q.resets_at, { timeStyle: "short" }))}</span>` : ""}<span>${esc(q.provenance || "—")}</span></div></article>`).join("")}</div>`;
}

function hallucinationReasonLabel(reason) {
  if (reason === "known_whisper_hallucination") return "Hallucination Whisper connue";
  if (reason === "non_lexical_output") return "Sortie non lexicale";
  return statusKeyLabel(reason);
}

function hallucinationCountList(values, { pattern = false } = {}) {
  const entries = Object.entries(values || {}).sort((a, b) => Number(b[1] || 0) - Number(a[1] || 0));
  if (!entries.length) return `<p class="muted">Aucune suppression enregistrée.</p>`;
  return `<div class="guard-count-list">${entries.map(([key, count]) => `<div><span>${esc(pattern ? key : hallucinationReasonLabel(key))}</span><strong>${esc(count)}</strong></div>`).join("")}</div>`;
}

function hallucinationSignalsView(signals) {
  if (!signals || typeof signals !== "object") return "";
  const primitives = Object.entries(signals).filter(([, value]) => ["string", "number", "boolean"].includes(typeof value));
  const weakReasons = Array.isArray(signals.weak_reasons) ? signals.weak_reasons : [];
  if (!primitives.length && !weakReasons.length) return "";
  return `<div class="guard-event__signals">${primitives.length ? statusKv(primitives.map(([key, value]) => [statusKeyLabel(key), statusScalarValue(key, value)]), "status-kv--compact") : ""}${weakReasons.length ? `<div class="capability-tags">${weakReasons.map(reason => `<span>${esc(statusKeyLabel(reason))}</span>`).join("")}</div>` : ""}</div>`;
}

function hallucinationGuardPanel(guard) {
  if (!guard || guard?.error) {
    return `<article class="panel hallucination-guard-panel"><div class="panel__head"><div><h2>Garde anti-hallucination Whisper</h2><p class="muted">Diagnostic read-only CCR-028.</p></div><span class="badge neutral">Indisponible</span></div><div class="panel__body"><p class="muted">Le backend ne fournit pas l’observabilité du garde anti-hallucination.</p></div></article>`;
  }
  const recent = Array.isArray(guard.recent) ? guard.recent : [];
  const thresholds = guard.thresholds || {};
  return `<article class="panel hallucination-guard-panel"><div class="panel__head"><div><h2>Garde anti-hallucination Whisper</h2><p class="muted">Segments écartés après Whisper et avant diarisation/persistance. Ils ne sont ni des lignes de transcript ni des erreurs de job.</p></div><span class="badge ${guard.enabled ? "success" : "neutral"}">${guard.enabled ? "Actif" : "Désactivé"}</span></div><div class="panel__body">
    <div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(guard.suppressed_segments ?? 0)}</strong><span>segments filtrés</span></div><div><strong>${esc(guard.suppressed_chunks ?? 0)}</strong><span>chunks concernés</span></div><div><strong>${esc(recent.length)}</strong><span>événements récents</span></div></div>
    ${statusKv([["Mode", guard.mode || "—"],["Sorties non lexicales", guard.drop_non_lexical ? "filtrées" : "conservées"]])}
    <div class="guard-grid"><section><h3>Par raison</h3>${hallucinationCountList(guard.by_reason)}</section><section><h3>Par motif</h3>${hallucinationCountList(guard.by_pattern, { pattern: true })}</section></div>
    ${Object.keys(thresholds).length ? `<div class="status-subsection"><h3>Seuils effectifs</h3>${statusObjectKv(thresholds)}</div>` : ""}
    <div class="status-subsection"><h3>Audit récent</h3>${recent.length ? `<div class="guard-event-list">${recent.map(event => `<article class="guard-event"><div class="guard-event__head"><strong>${esc(fmtDate(event.occurred_at, { timeStyle: "short" }))}</strong><span class="badge neutral">${esc(hallucinationReasonLabel(event.discarded_reason))}</span></div><p class="guard-event__text">${esc(event.text || "(sortie vide)")}</p><div class="meta">${event.stt_engine ? `<span>${esc(event.stt_engine)}</span>` : ""}${event.pattern_id ? `<span>motif ${esc(event.pattern_id)}</span>` : ""}${event.session_id != null ? `<span>session #${esc(event.session_id)}</span>` : ""}${event.job_id != null ? `<span>job ${esc(event.job_id)}</span>` : ""}${event.source_kind ? `<span>${esc(event.source_kind)}</span>` : ""}${event.start != null || event.end != null ? `<span>${esc(event.start ?? "—")} → ${esc(event.end ?? "—")} s</span>` : ""}</div>${hallucinationSignalsView(event.signals)}</article>`).join("")}</div>` : `<p class="muted">Aucun segment filtré dans la fenêtre d’audit.</p>`}</div>
  </div></article>`;
}


function batchStateMeta(state) {
  const normalized = String(state || "unknown").toLowerCase();
  if (normalized === "completed") return { tone: "success", label: "terminé" };
  if (normalized === "running") return { tone: "success", label: "en cours" };
  if (normalized === "cancelling") return { tone: "warn", label: "arrêt demandé" };
  if (normalized === "cancelled") return { tone: "neutral", label: "annulé" };
  if (normalized === "pending") return { tone: "neutral", label: "en attente" };
  if (normalized === "failed") return { tone: "warn", label: "échec" };
  return { tone: "neutral", label: normalized };
}

function batchCleanupMeta(job) {
  const cleanupState = String(job?.cleanup_state || "").toLowerCase();
  if (!cleanupState) return null;
  if (cleanupState === "completed") return { tone: "success", label: "nettoyé" };
  if (cleanupState === "running") return { tone: "success", label: "nettoyage LLM en cours" };
  if (cleanupState === "pending") return { tone: "neutral", label: "nettoyage LLM en attente" };
  if (cleanupState === "failed") return { tone: "warn", label: "nettoyage LLM en échec" };
  if (cleanupState === "disabled") return { tone: "neutral", label: "nettoyage LLM désactivé" };
  return { tone: "neutral", label: cleanupState };
}

function batchDisplayName(job) {
  const readable = String(job?.display_name || "").trim();
  if (readable) return readable;
  const backend = String(job?.backend || "Batch").trim();
  const model = String(job?.model || "").trim();
  return model && !backend.toLowerCase().includes(model.toLowerCase()) ? `${backend} ${model}` : backend;
}

function finiteBatchNumber(value) {
  const number = Number(value);
  return value !== null && value !== undefined && Number.isFinite(number) ? number : null;
}

function formatBatchSeconds(value) {
  const seconds = finiteBatchNumber(value);
  if (seconds == null) return "—";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const rounded = Math.max(0, Math.round(seconds));
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const rest = rounded % 60;
  return hours ? `${hours} h ${String(minutes).padStart(2, "0")} min` : `${minutes} min ${String(rest).padStart(2, "0")} s`;
}

function batchProgressMarkup(job) {
  const raw = finiteBatchNumber(job?.progress);
  if (raw == null) return "";
  const progress = Math.max(0, Math.min(1, raw));
  const percent = Math.round(progress * 100);
  const processed = finiteBatchNumber(job?.audio_processed_seconds);
  const total = finiteBatchNumber(job?.audio_total_seconds);
  const remaining = finiteBatchNumber(job?.audio_remaining_seconds);
  const eta = finiteBatchNumber(job?.eta_seconds);
  const currentChunk = finiteBatchNumber(job?.current_chunk);
  const chunkCount = finiteBatchNumber(job?.chunk_count);
  const rtf = finiteBatchNumber(job?.effective_rtf);
  return `<div class="batch-progress-block" aria-label="Progression batch ${esc(percent)} %"><div class="batch-progress-head"><strong>${esc(percent)} %</strong><span>${processed != null ? `${esc(formatBatchSeconds(processed))} traitées` : ""}${total != null ? ` / ${esc(formatBatchSeconds(total))}` : ""}</span></div><progress class="batch-progress" max="1" value="${esc(progress)}" aria-label="Progression ${esc(percent)} %">${esc(percent)} %</progress><div class="meta batch-progress-meta">${remaining != null ? `<span>${esc(formatBatchSeconds(remaining))} restantes</span>` : ""}${eta != null ? `<span>ETA ${esc(formatBatchSeconds(eta))}</span>` : ""}${currentChunk != null || chunkCount != null ? `<span>${esc(currentChunk ?? "—")} / ${esc(chunkCount ?? "—")} chunks</span>` : ""}${rtf != null ? `<span>RTF ${esc(rtf.toFixed(2))}</span>` : ""}</div></div>`;
}

function batchSttLabel(batch) {
  const stt = batch?.stt || {};
  const backend = stt.backend || "—";
  const model = stt.model || stt.local_whisper?.model || stt.local_moss?.model || stt.local_vosk?.model || stt.provider?.model || "";
  return `${backend}${model ? ` · ${model}` : ""}`;
}

function batchBlockReasonLabel(reason) {
  if (reason === "live_session_open") return "Une session live est ouverte.";
  if (reason === "processing_queue_busy") return "La file de traitement prioritaire est occupée.";
  if (reason === "outside_window") return "Aucune fenêtre batch n’est actuellement ouverte.";
  return reason && reason !== "none" ? statusKeyLabel(reason) : "";
}

function batchExecutionMeta(batch) {
  if (!batch?.enabled) return { tone: "neutral", label: "désactivé", reason: "Le worker batch est désactivé dans la configuration chargée." };
  if (batch?.config_source?.stale) return { tone: "warn", label: "restart requis", reason: "La configuration sur disque a changé depuis le démarrage du service API." };

  const schedule = batch?.schedule;
  if (schedule && typeof schedule === "object") {
    const mode = schedule.active_mode || "closed";
    if (mode === "closed") return { tone: "warn", label: "hors fenêtre", reason: "Les jobs peuvent être mis en file, mais aucune fenêtre d’exécution n’est actuellement ouverte." };
    if (mode === "guarded" && schedule.block_reason && schedule.block_reason !== "none") {
      return { tone: "warn", label: "protégé · en attente", reason: batchBlockReasonLabel(schedule.block_reason) || "Les garde-fous du mode protégé empêchent momentanément l’exécution." };
    }
    const pressure = batch?.pressure || {};
    if (Number(pressure.batch_running || 0) > 0) return { tone: "success", label: mode === "unrestricted" ? "en cours · libre" : "en cours · protégé", reason: mode === "unrestricted" ? "Fenêtre unrestricted : le batch est autorisé même en présence d’activité live." : "Fenêtre guarded : les garde-fous live/queue sont respectés." };
    if (Number(pressure.batch_pending || 0) > 0) return { tone: "success", label: mode === "unrestricted" ? "autorisé · libre" : "autorisé · protégé", reason: mode === "unrestricted" ? "Les jobs pending peuvent démarrer même si le poste est occupé." : "Les conditions protégées sont réunies pour les jobs pending." };
    return { tone: "success", label: mode === "unrestricted" ? "au repos · libre" : "au repos · protégé", reason: mode === "unrestricted" ? "Fenêtre unrestricted active ; aucun travail batch n’est en attente." : "Fenêtre guarded active ; aucun travail batch n’est en attente." };
  }

  // Compatibilité API 1.18.
  if (!batch?.window_open) return { tone: "warn", label: "hors fenêtre", reason: "Les jobs peuvent être mis en file, mais leur exécution attend la prochaine fenêtre configurée." };
  const pressure = batch?.pressure || {};
  if (batch?.pause_when_live_session_open && Number(pressure.open_sessions || 0) > 0) return { tone: "warn", label: "priorité live", reason: "Une session live est ouverte ; le batch cède la priorité." };
  if (batch?.require_idle_processing_queue && Number(pressure.processing_jobs || 0) > 0) return { tone: "warn", label: "attente file live", reason: "Des jobs de traitement live occupent la file." };
  if (Number(pressure.batch_running || 0) > 0) return { tone: "success", label: "en cours", reason: "Au moins une retranscription batch est en cours." };
  if (Number(pressure.batch_pending || 0) > 0) return { tone: "success", label: "prêt", reason: "Des jobs sont en attente et les conditions d’exécution sont réunies." };
  return { tone: "success", label: "au repos", reason: "Le batch est disponible et aucun travail n’est actuellement en attente." };
}

function batchStatusPanel(batch) {
  if (!batch || batch?.error) return `<article class="panel batch-status-panel"><div class="panel__head"><div><h2>Planification batch</h2><p class="muted">API 1.19 · source de vérité backend.</p></div><span class="badge neutral">indisponible</span></div><div class="panel__body"><p class="muted">Le statut batch n’est pas disponible.</p></div></article>`;
  const execution = batchExecutionMeta(batch);
  const source = batch.config_source || {};
  const schedule = batch.schedule || null;
  const guarded = schedule ? (Array.isArray(schedule.guarded_windows) ? schedule.guarded_windows : []) : (Array.isArray(batch.windows) ? batch.windows : []);
  const unrestricted = schedule && Array.isArray(schedule.unrestricted_windows) ? schedule.unrestricted_windows : [];
  const activeMode = schedule?.active_mode || (batch.window_open ? "guarded" : "closed");
  const blockReason = schedule?.block_reason || (batch.window_open ? "none" : "outside_window");
  return `<article class="panel batch-status-panel"><div class="panel__head"><div><h2>Planification batch</h2><p class="muted">CCR-037 · deux classes de fenêtres ; l’ordre et les bornes sont affichés exactement comme reçus.</p></div><span class="badge ${execution.tone}">${esc(execution.label)}</span></div><div class="panel__body">
    ${source.stale ? `<div class="alert warn compact-alert"><strong>Configuration batch obsolète dans le processus API</strong><span>Le fichier a été modifié depuis son chargement. Un restart du service API est requis pour appliquer la nouvelle configuration.</span></div>` : ""}
    <p class="muted">${esc(execution.reason)}</p>
    ${statusKv([
      ["Activation", batch.enabled ? "active" : "désactivée"],
      ["Mode actif", activeMode],
      ["Batch si machine libre", guarded.length ? guarded.join(" · ") : "aucune"],
      ["Batch autorisé même en activité", unrestricted.length ? unrestricted.join(" · ") : "aucune"],
      ["Raison de blocage", activeMode === "guarded" && blockReason !== "none" ? batchBlockReasonLabel(blockReason) : "aucune"],
      ["Timezone", batch.timezone || "—"],
      ["Auto-enqueue sessions fermées", batch.auto_enqueue_closed_sessions ? "oui" : "non"],
      ["Retraiter automatiquement les sessions déjà batchées", batch.auto_reprocess_completed_sessions ? "oui" : "non (recommandé)"],
      ["STT batch", batchSttLabel(batch)],
    ])}
    ${batch.auto_reprocess_completed_sessions ? `<div class="alert warn compact-alert"><strong>Retraitement automatique actif</strong><span>Un changement de configuration peut ré-enfiler des sessions déjà terminées. La valeur recommandée par CCR-043 est false ; l’UI utilise sinon des actions Retraiter explicites.</span></div>` : ""}
    ${schedule?.legacy_windows_in_use ? `<div class="alert compact-alert"><strong>Compatibilité planning historique</strong><span>Le backend utilise encore la clé <span class="code">windows</span> comme fenêtres guarded effectives.</span></div>` : ""}
    <div class="status-subsection"><h3>Configuration réellement chargée</h3>${statusKv([
      ["Fichier", source.path || "—"],
      ["Chargée", source.loaded_at ? fmtDate(source.loaded_at, { timeStyle: "short" }) : "—"],
      ["État", source.stale ? "modifiée depuis le démarrage · restart API requis" : "à jour"],
    ], "status-kv--compact")}</div>
  </div></article>`;
}

function batchPressurePanel(batch) {
  const pressure = batch?.pressure || {};
  return `<article class="panel batch-pressure-panel"><div class="panel__head"><div><h2>Charge & avancement</h2><p class="muted">API 1.25 · progression backend fondée sur les chunks terminés et persistés.</p></div><span class="badge ${Number(pressure.batch_failed || 0) ? "warn" : Number(pressure.batch_running || 0) ? "success" : "neutral"}">${Number(pressure.batch_running || 0)} running</span></div><div class="panel__body"><div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(pressure.batch_pending ?? 0)}</strong><span>pending</span></div><div><strong>${esc(pressure.batch_running ?? 0)}</strong><span>running</span></div><div><strong>${esc(pressure.batch_completed ?? 0)}</strong><span>completed</span></div><div><strong>${esc(pressure.batch_failed ?? 0)}</strong><span>failed</span></div><div><strong>${esc(pressure.open_sessions ?? 0)}</strong><span>sessions live</span></div><div><strong>${esc(pressure.processing_jobs ?? 0)}</strong><span>jobs live</span></div></div><p class="muted">Le pourcentage et l’ETA affichés sur les jobs récents viennent exclusivement du backend. L’ETA reste masquée tant qu’elle est indéterminable.</p></div></article>`;
}

function batchJobState(job) {
  return String(job?.state ?? job?.status ?? "").trim().toLowerCase();
}

function batchRecentJobsPanel(batch) {
  const recent = Array.isArray(batch?.recent) ? batch.recent : [];
  const statuses = [
    ["pending", "En attente"],
    ["running", "En cours"],
    ["cancelling", "Arrêt en cours"],
    ["completed", "Terminés"],
    ["cancelled", "Annulés"],
    ["failed", "Échecs"],
  ];
  if (!(state.batchStatusFilters instanceof Set)) state.batchStatusFilters = new Set(DEFAULT_BATCH_STATUS_VALUES);
  const selected = state.batchStatusFilters;
  const counts = new Map(statuses.map(([status]) => [status, recent.filter(job => batchJobState(job) === status).length]));
  const rows = recent.map(job => {
    const id = String(job?.id || "");
    const jobState = batchJobState(job);
    const meta = batchStateMeta(jobState);
    const cleanupMeta = batchCleanupMeta(job);
    const canCancel = ["pending", "running", "cancelling"].includes(jobState) && id && hasOperation("POST", CONTRACT_PATHS.batchCancel);
    const canDelete = !canCancel && jobState === "pending" && id && hasOperation("DELETE", CONTRACT_PATHS.batchTranscription);
    const bypassed = Array.isArray(job?.bypassed_guards) ? job.bypassed_guards.filter(Boolean) : [];
    const recovered = job?.recovered_after_restart === true || job?.recovered_after_restart === 1;
    return `<article class="operation-row batch-status-job${selected.has(jobState) ? "" : " is-filtered-out"}" data-batch-status-row="${esc(jobState)}" ${selected.has(jobState) ? "" : "hidden"}><div><strong>${esc(batchDisplayName(job))}</strong><div class="meta"><span class="badge ${meta.tone}">STT ${esc(meta.label)}</span>${cleanupMeta ? `<span class="badge ${cleanupMeta.tone}">${esc(cleanupMeta.label)}</span>` : ""}${recovered ? `<span class="badge warn">Reprise après redémarrage</span>` : ""}${job?.run_now ? `<span class="badge warn">Exécution forcée</span>` : ""}${job?.session_id != null ? `<a href="/sessions/${encodeURIComponent(job.session_id)}?tab=documents" data-link>session #${esc(job.session_id)}</a>` : ""}${job?.created_at ? `<span>créé ${esc(fmtDate(job.created_at, { timeStyle: "short" }))}</span>` : ""}${job?.started_at ? `<span>démarré ${esc(fmtDate(job.started_at, { timeStyle: "short" }))}</span>` : ""}${recovered && job?.recovered_at ? `<span>repris ${esc(fmtDate(job.recovered_at, { timeStyle: "short" }))}</span>` : ""}${job?.completed_at ? `<span>STT terminé ${esc(fmtDate(job.completed_at, { timeStyle: "short" }))}</span>` : ""}${job?.cancelled_at ? `<span>annulé ${esc(fmtDate(job.cancelled_at, { timeStyle: "short" }))}</span>` : ""}</div>${batchProgressMarkup(job)}${job?.last_error ? `<p class="error-text">${esc(job.last_error)}</p>` : ""}${job?.cleanup_last_error ? `<p class="muted">Nettoyage LLM : ${esc(job.cleanup_last_error)}${job?.cleanup_next_attempt_at ? ` · retry ${esc(fmtDate(job.cleanup_next_attempt_at, { timeStyle: "short" }))}` : ""}</p>` : ""}<details class="tool-details"><summary>Détails techniques</summary><div class="meta"><span>id ${esc(id || "—")}</span><span>${esc(job?.backend || "—")}</span><span>${esc(job?.model || "—")}</span>${job?.segment_count != null ? `<span>${esc(job.segment_count)} segment(s)</span>` : ""}${job?.cleanup_attempts != null ? `<span>${esc(job.cleanup_attempts)} tentative(s) nettoyage</span>` : ""}${job?.cleanup_provider ? `<span>LLM ${esc(job.cleanup_provider)}${job?.cleanup_model ? ` · ${esc(job.cleanup_model)}` : ""}</span>` : ""}${job?.raw_document_id != null ? `<span>brut #${esc(job.raw_document_id)}</span>` : ""}${job?.cleanup_document_id != null ? `<span>nettoyé #${esc(job.cleanup_document_id)}</span>` : ""}${recovered && job?.recovery_count != null ? `<span>${esc(job.recovery_count)} reprise(s)</span>` : ""}${job?.processing_elapsed_seconds != null ? `<span>${esc(formatBatchSeconds(job.processing_elapsed_seconds))} calcul</span>` : ""}</div>${job?.run_now ? `<div class="muted">Run now${bypassed.length ? ` · garde-fous contournés : ${esc(bypassed.join(", "))}` : ""}</div>` : ""}${job?.config_hash ? `<div class="muted code-path">config ${esc(job.config_hash)}</div>` : ""}${recovered && job?.logical_key ? `<div class="muted code-path">travail logique ${esc(job.logical_key)}</div>` : ""}</details></div><div class="actions">${canCancel ? `<button class="btn small ghost cancel-status-batch" type="button" data-batch-id="${esc(id)}" data-batch-state="${esc(jobState)}">${jobState === "pending" ? "Annuler" : jobState === "cancelling" ? "Arrêt demandé" : "Arrêter"}</button>` : ""}${canDelete ? `<button class="btn small ghost delete-status-batch" type="button" data-batch-id="${esc(id)}">Retirer de la file</button>` : ""}</div></article>`;
  }).join("");
  const visible = recent.filter(job => selected.has(batchJobState(job))).length;
  return `<article class="panel batch-recent-panel"><div class="panel__head"><div><h2>Jobs récents</h2><p class="muted">Filtre multi-statut du STT persisté dans l’URL. Le nettoyage LLM est affiché séparément : un batch STT terminé peut rester en attente de nettoyage sans être considéré en échec.</p></div><span class="badge neutral" id="batch-visible-count">${esc(visible)} / ${esc(recent.length)}</span></div><div class="panel__body">
    <div class="batch-status-filterbar" role="group" aria-label="Filtrer les batchs par statut">${statuses.map(([status, label]) => `<button class="filter-pill batch-status-filter" type="button" data-batch-status-filter="${esc(status)}" aria-pressed="${selected.has(status)}">${esc(label)} <span>${esc(counts.get(status) || 0)}</span></button>`).join("")}<span class="batch-filter-presets"><button class="btn small ghost batch-filter-active" type="button">Actifs</button><button class="btn small ghost batch-filter-all" type="button">Tous</button></span></div>
    <div id="batch-status-job-list">${rows}</div>
    <p class="muted" id="batch-status-filter-empty" ${visible ? "hidden" : ""}>Aucun job ne correspond aux statuts sélectionnés.</p>
  </div></article>`;
}

function batchOverviewPanel(batch) {
  if (!batch || batch?.error) return "";
  const execution = batchExecutionMeta(batch);
  const pressure = batch.pressure || {};
  return `<article class="panel"><div class="panel__head"><div><h2>Batch offline</h2><p class="muted">Supervision dédiée CCR-031.</p></div><span class="badge ${execution.tone}">${esc(execution.label)}</span></div><div class="panel__body"><div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(pressure.batch_pending ?? 0)}</strong><span>pending</span></div><div><strong>${esc(pressure.batch_running ?? 0)}</strong><span>running</span></div><div><strong>${esc(pressure.batch_failed ?? 0)}</strong><span>failed</span></div></div><p class="muted">${esc(execution.reason)}</p><a class="btn small secondary" href="/status?view=batch" data-link>Ouvrir Status → Batch</a></div></article>`;
}

function statusDeferredLinkPanel(title, detail, href) {
  return `<article class="panel status-deferred-link"><div class="panel__head"><div><h2><span class="ambient-source-mark" aria-hidden="true"></span>${esc(title)}</h2><p class="muted">Chargement différé</p></div></div><div class="panel__body"><p>${esc(detail)}</p><a class="btn small secondary" href="${esc(href)}" data-link>Ouvrir</a></div></article>`;
}

async function renderStatus() {
  const requestedStatusView = new URLSearchParams(location.search).get("view");
  const availableStatusViews = [
    "overview", "processing", "capture", "system",
    ...(hasOperation("GET", CONTRACT_PATHS.sttSelection) && hasOperation("GET", CONTRACT_PATHS.sttModels) ? ["stt"] : []),
    ...(hasOperation("GET", CONTRACT_PATHS.batchStatus) ? ["batch"] : []),
  ];
  const activeView = availableStatusViews.includes(requestedStatusView) ? requestedStatusView : "overview";
  if (activeView === "batch") state.batchStatusFilters = batchStatusFiltersFromSearch(location.search);
  const needs = {
    overview: new Set(["health", "runtime", "stt", "metrics", "captureState"]),
    processing: new Set(["health", "runtime", "stt", "metrics", "sttBackends", "diarization", "diarizationBackends", "quotas", "routing", "routingStats", "hallucinationGuard", "captureState"]),
    stt: new Set(["health", "stt", "sttBackends", "sttSelection", "sttModels", "captureState"]),
    batch: new Set(["health", "runtime", "metrics", "captureState", "batch"]),
    capture: new Set(["health", "runtime", "captureState", "captureSources", "retention", "storage"]),
    system: new Set(["health", "runtime", "metrics", "recognition", "storage", "captureState"]),
  }[activeView] || new Set(["health"]);
  const optional = (key, supported, fn, fallback = null) => needs.has(key) && supported ? fn() : Promise.resolve(fallback);
  const [healthR, runtimeR, sttR, metricsR, recognitionR, storageR, sttBackendsR, sttSelectionR, sttModelsR, diarizationR, diarizationBackendsR, quotasR, routingR, routingStatsR, hallucinationGuardR, captureStateR, captureSourcesR, retentionR, batchR] = await Promise.allSettled([
    optional("health", true, () => api.health()),
    optional("runtime", true, () => api.status()),
    optional("stt", true, () => api.sttStatus()),
    optional("metrics", true, () => api.metrics()),
    optional("recognition", hasOperation("GET", "/api/v1/speaker-recognition/status"), () => api.speakerRecognitionStatus()),
    optional("storage", hasOperation("GET", "/api/v1/storage"), () => api.storage()),
    optional("sttBackends", hasOperation("GET", "/api/v1/stt/backends"), () => api.sttBackends()),
    optional("sttSelection", hasOperation("GET", CONTRACT_PATHS.sttSelection), () => api.sttSelection()),
    optional("sttModels", hasOperation("GET", CONTRACT_PATHS.sttModels), () => api.sttModels()),
    optional("diarization", hasOperation("GET", "/api/v1/diarization/status"), () => api.diarizationStatus()),
    optional("diarizationBackends", hasOperation("GET", "/api/v1/diarization/backends"), () => api.diarizationBackends()),
    optional("quotas", hasOperation("GET", "/api/v1/provider-quotas"), () => api.providerQuotas(), { items: [] }),
    optional("routing", hasOperation("GET", CONTRACT_PATHS.sttRouting), () => api.sttRouting()),
    optional("routingStats", hasOperation("GET", CONTRACT_PATHS.sttRoutingStats), () => api.sttRoutingStats({ limit: 12 })),
    optional("hallucinationGuard", hasOperation("GET", CONTRACT_PATHS.hallucinationGuard), () => api.sttHallucinationGuard({ limit: 20 })),
    optional("captureState", hasOperation("GET", CONTRACT_PATHS.captureState), () => api.captureState()),
    optional("captureSources", hasOperation("GET", CONTRACT_PATHS.captureSources), () => api.captureSources(), { items: [] }),
    optional("retention", hasOperation("GET", "/api/v1/audio-retention"), () => api.audioRetention()),
    optional("batch", hasOperation("GET", CONTRACT_PATHS.batchStatus), () => api.batchStatus()),
  ]);
  const health = adminSettled(healthR);
  const runtime = adminSettled(runtimeR);
  const stt = adminSettled(sttR);
  const metrics = adminSettled(metricsR);
  const recognition = adminSettled(recognitionR);
  const storage = adminSettled(storageR);
  const sttBackends = adminSettled(sttBackendsR);
  const sttSelection = adminSettled(sttSelectionR);
  const sttModels = adminSettled(sttModelsR);
  const diarization = adminSettled(diarizationR);
  const diarizationBackends = adminSettled(diarizationBackendsR);
  const quotas = apiItems(adminSettled(quotasR), "quotas");
  const routing = adminSettled(routingR);
  const routingStats = adminSettled(routingStatsR);
  const hallucinationGuard = adminSettled(hallucinationGuardR);
  const captureState = adminSettled(captureStateR);
  if (captureState && !captureState?.error) state.captureState = captureState;
  const captureSourcesData = adminSettled(captureSourcesR);
  const captureSources = apiItems(captureSourcesData, "sources");
  const retention = adminSettled(retentionR);
  const batch = adminSettled(batchR);
  const provider = providerBlockSummary(health, stt, metrics);
  const queue = health?.queue || stt?.queue || {};
  const routingBacklog = routing?.backlog || {};
  const backlog = Number(routingBacklog.pending_chunks ?? metrics?.backlog_chunks ?? 0);
  const running = Number(routingBacklog.running_chunks ?? 0);
  const pendingAudioSeconds = Number(routingBacklog.pending_audio_seconds ?? metrics?.backlog_audio_seconds ?? 0);
  const runningAudioSeconds = Number(routingBacklog.running_audio_seconds ?? 0);
  const workAudioSeconds = Number(routingBacklog.work_audio_seconds ?? pendingAudioSeconds + runningAudioSeconds);
  const jobs = metrics?.jobs || {};
  const recordingEnabled = captureState?.recording_enabled ?? !Boolean(health?.paused);
  const liveTranscriptionPreference = captureState?.live_transcription_preference ?? stt?.stt_mode !== "record-only";
  const liveTranscriptionActive = captureState?.live_transcription_active ?? (recordingEnabled && liveTranscriptionPreference);
  const capturePaused = !recordingEnabled;
  const activeSources = captureSources.filter(item => item?.effective_enabled);
  const sttMode = stt?.stt_mode || health?.stt_mode || "—";
  const selectedSttBackend = stt?.backend || health?.stt_backend || sttBackends?.selected || "—";
  const selectedSttDescriptor = stt?.backend_status || health?.stt_backend_status || apiItems(sttBackends, "items").find(item => item?.selected || item?.id === selectedSttBackend) || null;
  const sttBackendReady = selectedSttDescriptor?.ready ?? selectedSttDescriptor?.available ?? selectedSttDescriptor?.configured;
  const selectedDiarizationBackend = diarization?.backend || health?.diarization_backend || diarizationBackends?.selected || "off";
  const selectedDiarizationDescriptor = diarization?.backend_status || health?.diarization_backend_status || apiItems(diarizationBackends, "items").find(item => item?.selected || item?.id === selectedDiarizationBackend) || null;
  const diarizationRequired = Boolean(diarization?.required ?? selectedDiarizationDescriptor?.required);
  const diarizationReady = selectedDiarizationBackend === "off" ? true : (selectedDiarizationDescriptor?.ready ?? selectedDiarizationDescriptor?.available ?? selectedDiarizationDescriptor?.configured);
  const sttHasNativeDiarization = Boolean(selectedSttDescriptor?.capabilities?.diarization);
  const totalStorage = Number(storage?.bytes ?? Object.values(storage?.sizes_bytes || {}).reduce((a,b)=>a+Number(b||0),0));
  const storageRoot = storage?.data_root || storage?.paths?.data_root || storage?.database_path || storage?.paths?.database || "—";
  const alerts = [];
  if (!health?.ok) alerts.push(["error", "Backend/API indisponible", "Vérifier le daemon Ambient et le service API."]);
  if (capturePaused) alerts.push(["warn", "Record désactivé", "Aucun nouvel audio n’est capturé. La préférence Live reste mémorisée indépendamment."]);
  if (recordingEnabled && !liveTranscriptionPreference) alerts.push(["warn", "Transcription live désactivée", "Record continue de capturer l’audio sans lancer de nouveaux appels STT live."]);
  if (backlog > 0) alerts.push(["warn", `Backlog STT : ${backlog} chunk(s)`, `${pendingAudioSeconds.toFixed(1)} s audio en attente${routingBacklog.oldest_pending_age_seconds != null ? ` · plus ancien ${statusScalarValue("oldest_pending_age_seconds", routingBacklog.oldest_pending_age_seconds)}` : ""}.`]);
  if (provider.tone !== "success" && selectedSttBackend === "provider") alerts.push(["warn", provider.title, provider.detail]);
  for (const quota of quotas) if (quota?.status === "exhausted" || quota?.status === "warning") alerts.push([quota.status === "exhausted" ? "error" : "warn", `Quota ${quota.service || "provider"} ${quota.status === "exhausted" ? "épuisé" : "faible"}`, `${quota.provider_name || "provider"}${quota.remaining != null ? ` · restant ${quota.remaining}${quota.unit ? ` ${quota.unit}` : ""}` : ""}${quota.resets_at ? ` · reset ${fmtDate(quota.resets_at, { timeStyle: "short" })}` : ""}`]);
  if (sttBackendReady === false) alerts.push(["warn", `Backend STT ${sttBackendName(selectedSttBackend)} non prêt`, selectedSttDescriptor?.last_error || "Vérifier la configuration locale du moteur STT."]);
  if (sttSelection?.restart_required) alerts.push(["warn", "Restart STT requis", "Une sélection STT persistée n’est pas encore appliquée par tous les processus. Consulter Status → STT."]);
  if (selectedDiarizationBackend !== "off" && diarizationReady === false) alerts.push([diarizationRequired ? "error" : "warn", `Diarisation ${diarizationBackendName(selectedDiarizationBackend)} non prête`, selectedDiarizationDescriptor?.last_error || (diarizationRequired ? "La diarisation est configurée comme requise." : "La diarisation est best-effort : le transcript STT reste conservé.")]);
  if (batch?.config_source?.stale) alerts.push(["warn", "Configuration batch modifiée", "Le service API utilise encore l’ancienne configuration ; un restart API est requis."]);
  if (Number(batch?.pressure?.batch_failed || 0) > 0) alerts.push(["warn", `${batch.pressure.batch_failed} batch(s) en échec`, "Consulter Status → Batch pour les jobs récents et leurs erreurs."]);

  const summary = `<section class="status-summary-strip" aria-label="Synthèse permanente">
    <div><span class="status-dot ${capturePaused ? "warn" : "ok"}"></span><strong>Capture</strong><span>${capturePaused ? "pause" : `${activeSources.length || "—"} active(s)`}</span></div>
    <div><span class="status-dot ${sttMode === "active" && sttBackendReady !== false ? "ok" : "warn"}"></span><strong>STT</strong><span>${esc(sttBackendName(selectedSttBackend))}</span></div>
    <div><span class="status-dot ${hallucinationGuard?.enabled ? "ok" : ""}"></span><strong>Filtrage</strong><span>${hallucinationGuard?.error ? "indisponible" : `${esc(hallucinationGuard?.suppressed_segments ?? 0)} supprimé(s)`}</span></div>
    <div class="${backlog ? "is-attention" : ""}"><span class="status-dot ${backlog ? "warn" : "ok"}"></span><strong>Queue</strong><span>${esc(backlog)} pending · ${esc(running)} running · ${esc(pendingAudioSeconds.toFixed(1))} s</span></div>
    <div><span class="status-dot ${routing?.error ? "warn" : "ok"}"></span><strong>Route</strong><span>${esc(routing?.active_route || routing?.mode || "—")}${routingStats && !routingStats?.error && routingStats?.percentages?.overflow_audio != null ? ` · API ${esc(routingPercent(routingStats.percentages.overflow_audio))}` : ""}</span></div>
    <div><span class="status-dot ${selectedDiarizationBackend === "off" ? "" : diarizationReady === false ? "warn" : "ok"}"></span><strong>Diarisation</strong><span>${esc(selectedDiarizationBackend === "off" ? "off" : diarizationBackendName(selectedDiarizationBackend))}</span></div>
    ${hasOperation("GET", CONTRACT_PATHS.batchStatus) ? (batch ? (() => { const meta = batchExecutionMeta(batch); return `<div><span class="status-dot ${meta.tone === "success" ? "ok" : meta.tone === "warn" ? "warn" : ""}"></span><strong>Batch</strong><span>${esc(meta.label)} · ${esc(batch?.pressure?.batch_pending ?? 0)} pending / ${esc(batch?.pressure?.batch_running ?? 0)} running</span></div>`; })() : `<div><span class="status-dot"></span><strong>Batch</strong><span>chargé à l’ouverture</span></div>`) : ""}
    <div><span class="status-dot ${provider.tone === "success" ? "ok" : "warn"}"></span><strong>Provider</strong><span>${esc(provider.tone === "success" ? "OK" : "attention")}</span></div>
    <div><span class="status-dot ${storage ? (storage?.error ? "warn" : "ok") : ""}"></span><strong>Stockage</strong><span>${storage ? esc(storage?.archive_on_close ? "hot → archive" : "hot") : "chargé à l’ouverture"}</span></div>
  </section>`;

  const queuePanel = `<article class="panel status-focus-panel"><div class="panel__head"><div><h2>File de traitement STT</h2><p class="muted">Vue agrégée de la charge contractée. L’API ne publie pas encore une liste globale ligne par ligne de chaque chunk STT.</p></div><span class="badge ${backlog ? "warn" : "success"}">${backlog ? "Retard" : "À jour"}</span></div><div class="panel__body"><div class="status-queue-metrics"><div><strong>${esc(backlog)}</strong><span>pending</span></div><div><strong>${esc(running)}</strong><span>running</span></div><div><strong>${esc(pendingAudioSeconds.toFixed(1))} s</strong><span>audio en attente</span></div><div><strong>${esc(workAudioSeconds.toFixed(1))} s</strong><span>travail total</span></div></div>${statusKv([["Plus ancien pending", routingBacklog.oldest_pending_age_seconds != null ? statusScalarValue("oldest_pending_age_seconds", routingBacklog.oldest_pending_age_seconds) : "—"],["Spool", `${metrics?.spool_files ?? 0} fichier(s) · ${formatBytes(metrics?.spool_bytes ?? 0)}`],["File STT runtime", `${Object.values(queue).reduce((a,b)=>a+Number(b||0),0)} élément(s)`]])}</div></article>`;

  const routingPanel = `<article class="panel"><div class="panel__head"><div><h2>Routage STT</h2><p class="muted">Décision appliquée uniquement au démarrage d’un nouveau job.</p></div><span class="badge ${routing?.mode === "hybrid" ? "success" : "neutral"}">${esc(routing?.mode || "fixed")}</span></div><div class="panel__body">${sttRoutingSummary(routing)}${routing?.local && !routing?.error ? `<div class="status-subsection"><h3>Chemin local</h3>${statusObjectKv(routing.local)}</div>` : ""}${routing?.overflow && !routing?.error ? `<div class="status-subsection"><h3>Délestage provider</h3>${statusObjectKv(routing.overflow)}</div>` : ""}${routing?.overflow_config_error ? `<div class="alert warn compact-alert"><strong>Configuration overflow</strong><span>${esc(routing.overflow_config_error)}</span></div>` : ""}</div></article>`;

  const routingStatsPanel = sttRoutingStatsPanel(routingStats);
  const routingStatsOverviewPanel = routingStats && !routingStats?.error ? `<article class="panel"><div class="panel__head"><div><h2>Répartition STT</h2><p class="muted">Historique du routage effectif CCR-029.</p></div><span class="badge ${routingStats.mode === "hybrid" ? "success" : "neutral"}">${esc(routingStats.mode || "—")}</span></div><div class="panel__body"><div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(routingPercent(routingStatsShares(routingStats).local))}</strong><span>audio local</span></div><div><strong>${esc(routingPercent(routingStats.percentages?.overflow_audio))}</strong><span>audio API</span></div><div><strong>${esc(routingStats.transitions?.to_overflow ?? 0)} / ${esc(routingStats.transitions?.to_local ?? 0)}</strong><span>bascule(s) / retour(s)</span></div></div>${routingStats.text_metrics?.complete ? `<p class="muted">Texte API : ${esc(routingPercent(routingStats.percentages?.overflow_words))} · couverture complète.</p>` : `<p class="muted">Texte API : ${esc(routingPercent(routingStats.percentages?.overflow_words))} · couverture ${esc(routingPercent(routingStats.text_metrics?.coverage_percent))}.</p>`}<a class="btn small secondary" href="/status?view=processing" data-link>Voir l’historique de routage</a></div></article>` : "";

  const sttPanel = `<article class="panel"><div class="panel__head"><div><h2>Moteur STT</h2><p class="muted">Moteur réellement sélectionné et état runtime.</p></div><span class="badge ${sttBackendReady === false || sttMode !== "active" ? "warn" : "success"}">${esc(sttMode)}</span></div><div class="panel__body"><div class="status-main-value">${esc(sttBackendName(selectedSttBackend))}</div>${statusKv([["Modèle", selectedSttDescriptor?.model || selectedSttDescriptor?.model_path || "—"],["Runtime", selectedSttDescriptor?.runtime || selectedSttDescriptor?.provider || "—"],["Device", selectedSttDescriptor?.device || "—"],["Threads", selectedSttDescriptor?.threads != null ? `${selectedSttDescriptor.threads}` : "—"],["Dernier traitement", selectedSttDescriptor?.last_duration_ms != null ? `${selectedSttDescriptor.last_duration_ms} ms` : "—"],["Dernier succès", selectedSttDescriptor?.last_success_at ? fmtDate(selectedSttDescriptor.last_success_at, { timeStyle: "short" }) : "—"]])}<div class="capability-tags">${sttCapabilityTags(selectedSttDescriptor?.capabilities)}</div>${selectedSttDescriptor?.last_error ? `<div class="alert error compact-alert"><strong>Dernière erreur STT</strong><span>${esc(selectedSttDescriptor.last_error)}</span></div>` : ""}</div></article>`;

  const diarizationPanel = `<article class="panel"><div class="panel__head"><h2>Diarisation</h2><span class="badge ${selectedDiarizationBackend === "off" ? "neutral" : diarizationReady === false ? "warn" : "success"}">${esc(selectedDiarizationBackend === "off" ? "Désactivée" : diarizationReady === false ? "Attention" : "Active")}</span></div><div class="panel__body"><div class="status-main-value">${esc(diarizationBackendName(selectedDiarizationBackend))}</div>${statusKv([["Mode", diarizationRequired ? "requise" : "best-effort"],["Runtime", selectedDiarizationDescriptor?.runtime || "—"],["Seuil cluster", selectedDiarizationDescriptor?.cluster_threshold ?? "—"],["Clusters", selectedDiarizationDescriptor?.num_clusters === 0 ? "automatiques" : selectedDiarizationDescriptor?.num_clusters ?? "—"],["Dernier traitement", selectedDiarizationDescriptor?.last_duration_ms != null ? `${selectedDiarizationDescriptor.last_duration_ms} ms` : "—"]])}<div class="capability-tags">${diarizationCapabilityTags(selectedDiarizationDescriptor?.capabilities)}</div><p class="muted">${sttHasNativeDiarization ? "Le STT actif fournit déjà des labels speakers natifs : ils gardent la priorité." : selectedDiarizationBackend === "off" ? "Aucune diarisation externe n’est appliquée." : "Les intervalles speakers sont produits localement puis fusionnés avec les timestamps STT."}</p>${selectedDiarizationDescriptor?.last_error ? `<div class="alert ${diarizationRequired ? "error" : "warn"} compact-alert"><strong>Dernière erreur</strong><span>${esc(selectedDiarizationDescriptor.last_error)}</span></div>` : ""}</div></article>`;

  const capturePanel = `<article class="panel"><div class="panel__head"><div><h2>Record & transcription live</h2><p class="muted">CCR-045 · deux préférences indépendantes, source de vérité <span class="code">/capture/state</span>.</p></div><span class="badge ${recordingEnabled ? "success" : "neutral"}">Record ${recordingEnabled ? "ON" : "OFF"}</span></div><div class="panel__body">
    <div class="capture-mode-controls">
      <button class="btn small ${recordingEnabled ? "" : "secondary"} status-capture-toggle" type="button" data-field="recording_enabled" aria-pressed="${recordingEnabled}">Record ${recordingEnabled ? "ON" : "OFF"}</button>
      <button class="btn small ${liveTranscriptionPreference ? "" : "secondary"} status-capture-toggle" type="button" data-field="live_transcription_preference" aria-pressed="${liveTranscriptionPreference}">Transcription live ${liveTranscriptionPreference ? "ON" : "OFF"}</button>
      <span class="badge ${liveTranscriptionActive ? "success" : "neutral"}">Live effectif ${liveTranscriptionActive ? "actif" : "inactif"}</span>
    </div>
    <p class="muted">${!recordingEnabled && liveTranscriptionPreference ? "La préférence Live reste ON mais l’activité effective est OFF tant que Record est arrêté." : recordingEnabled && !liveTranscriptionPreference ? "L’audio est enregistré sans transcription live ; il reste disponible pour le traitement batch ultérieur." : "Record et Live sont pilotés séparément, persistés par le backend et restaurés tels quels après restart."}</p>
    <div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(activeSources.length)}</strong><span>sources actives</span></div><div><strong>${esc(captureSources.length)}</strong><span>détectées</span></div><div><strong>${esc(captureSources.filter(item => item?.preference === false).length)}</strong><span>désactivées explicitement</span></div></div>${captureSourcesPanel(captureSourcesData)}</div></article>`;

  const retentionPanel = `<article class="panel"><div class="panel__head"><h2>Rétention audio</h2><span class="badge neutral">${esc(retention?.mode || "—")}</span></div><div class="panel__body">${retention?.error ? `<div class="alert warn compact-alert"><strong>État indisponible</strong><span>${esc(retention.error.message || retention.error.code || "Erreur")}</span></div>` : statusKv([["Mode", retention?.mode || "—"],["Racine", retention?.root || storage?.retained_audio_path || "—"],["Sessions conservées", retention?.keep_sessions ?? "—"],["Âge max", retention?.max_age_days != null ? `${retention.max_age_days} jour(s)` : "—"],["Taille max", retention?.max_disk_mb != null ? `${retention.max_disk_mb} Mo` : "—"],["Archives", retention?.archives ?? "—"],["Volume", formatBytes(retention?.bytes ?? storage?.retained_audio_bytes ?? 0)],["Durée", retention?.duration_ms != null ? fmtDuration(retention.duration_ms) : "—"]])}</div></article>`;

  const storagePanel = `<article class="panel"><div class="panel__head"><div><h2>Stockage hot / cold</h2><p class="muted">La copie chaude reste la source de vérité si le déplacement vers l’archive échoue.</p></div><span class="badge ${storage?.error ? "warn" : "success"}">${storage?.error ? "Attention" : "OK"}</span></div><div class="panel__body"><div class="status-main-value">${esc(formatBytes(totalStorage))}</div><div class="storage-tier-list"><div><strong>Hot</strong><span class="code">${esc(storage?.hot_root || storageRoot)}</span></div><div><strong>Archive</strong><span class="code">${esc(storage?.archive_root || storage?.retained_audio_path || "—")}</span></div><div><strong>Staging audio</strong><span class="code">${esc(storage?.retained_audio_staging_path || "—")}</span></div></div>${statusKv([["Archivage à la fermeture", storage?.archive_on_close ? "oui" : "non"],["Base SQLite", storage?.database_path || "—"],["Journal événements", storage?.event_log_path || "—"],["Audio retenu", formatBytes(storage?.retained_audio_bytes ?? 0)]])}</div></article>`;

  const systemPanel = `<article class="panel"><div class="panel__head"><h2>Backend & runtime</h2>${statusBooleanLabel(Boolean(health?.ok), "Disponible", "Indisponible")}</div><div class="panel__body">${statusKv([["Version backend", health?.backend_version || runtime?.backend_version || "—"],["Version API", health?.api_version || "—"],["Daemon", health?.daemon_running ? "actif" : "inactif"],["SSE UI", state.eventStatus === "online" ? "connecté" : state.eventStatus === "connecting" ? "connexion" : "hors ligne"],["Record", recordingEnabled ? "ON" : "OFF"],["Préférence Live", liveTranscriptionPreference ? "ON" : "OFF"],["Live effectif", liveTranscriptionActive ? "actif" : "inactif"],["STT", sttMode]])}</div></article>`;

  const metricsPanel = `<article class="panel"><div class="panel__head"><h2>Métriques</h2><span class="badge neutral">runtime</span></div><div class="panel__body">${statusKv([["Sessions", metrics?.sessions_total ?? "—"],["Segments", metrics?.segments_total ?? "—"],["Profils speakers actifs", metrics?.speaker_profiles_active ?? "—"],["Candidats sessions fantômes", metrics?.ghost_session_candidates ?? "—"],["Spool", `${metrics?.spool_files ?? 0} fichier(s) · ${formatBytes(metrics?.spool_bytes ?? 0)}`]])}<div class="status-subsection"><h3>Jobs</h3>${Object.keys(jobs).length ? statusObjectKv(jobs) : `<p class="muted">Aucun compteur de job exposé.</p>`}</div></div></article>`;

  const recognitionPanel = `<article class="panel"><div class="panel__head"><h2>Reconnaissance speaker</h2>${statusBooleanLabel(Boolean(recognition?.backend), recognition?.neural?.ready ? "Neural prêt" : "Disponible", "Indisponible")}</div><div class="panel__body"><div class="status-main-value">${esc(recognition?.backend || "—")}</div>${statusKv([["Modèle portable", recognition?.portable_model || "—"],["Neural prêt", recognition?.neural?.ready == null ? "—" : recognition.neural.ready ? "oui" : "non"],["Modèle neural", recognition?.neural?.model || recognition?.neural?.model_id || "—"],["Calibrations", Array.isArray(recognition?.calibrations) ? recognition.calibrations.length : 0],["Modèles non résolus", Array.isArray(recognition?.unresolved_models) ? recognition.unresolved_models.length : 0]])}<a class="btn small secondary" href="/speakers?view=recognition" data-link>Ouvrir la reconnaissance</a></div></article>`;

  const hallucinationPanel = hallucinationGuardPanel(hallucinationGuard);
  const hallucinationOverviewPanel = `<article class="panel"><div class="panel__head"><div><h2>Filtrage Whisper</h2><p class="muted">CCR-028 · diagnostic, jamais injecté dans le transcript.</p></div><span class="badge ${hallucinationGuard?.enabled ? "success" : "neutral"}">${hallucinationGuard?.enabled ? "Actif" : hallucinationGuard?.error ? "Indisponible" : "Désactivé"}</span></div><div class="panel__body"><div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(hallucinationGuard?.suppressed_segments ?? 0)}</strong><span>segments filtrés</span></div><div><strong>${esc(hallucinationGuard?.suppressed_chunks ?? 0)}</strong><span>chunks</span></div><div><strong>${esc(Array.isArray(hallucinationGuard?.recent) ? hallucinationGuard.recent.length : 0)}</strong><span>audit récent</span></div></div><a class="btn small secondary" href="/status?view=processing" data-link>Voir le diagnostic STT</a></div></article>`;

  let body = "";
  if (activeView === "processing") body = `<section class="status-layout status-layout--processing">${queuePanel}${sttPanel}${hallucinationPanel}${routingPanel}${routingStatsPanel}<article class="panel"><div class="panel__head"><h2>Quotas provider</h2><span class="badge ${quotas.some(q => q?.status === "exhausted") ? "warn" : quotas.length ? "success" : "neutral"}">${quotas.length ? `${esc(quotas.length)} service(s)` : "Indisponible"}</span></div><div class="panel__body">${provider.tone !== "success" ? `<div class="alert warn compact-alert"><strong>${esc(provider.title)}</strong><span>${esc(provider.detail)}</span></div>` : ""}${statusQuotaRows(quotas)}</div></article>${diarizationPanel}${metricsPanel}</section>`;
  else if (activeView === "stt") body = `${sttSelectionView(sttSelection, sttModels)}<section class="status-layout"><article class="panel"><div class="panel__head"><div><h2>Backends runtime</h2><p class="muted">Diagnostic historique des moteurs chargés ; la sélection utilisateur passe uniquement par les model_id publiés par API 1.19.</p></div></div><div class="panel__body">${sttBackendCatalogView(sttBackends)}</div></article></section>`;
  else if (activeView === "batch") body = `<section class="status-layout status-layout--batch">${batchStatusPanel(batch)}${batchPressurePanel(batch)}${batchRecentJobsPanel(batch)}</section>`;
  else if (activeView === "capture") body = `<section class="status-layout status-layout--capture">${capturePanel}${retentionPanel}${storagePanel}</section>`;
  else if (activeView === "system") body = `<section class="status-layout status-layout--system">${systemPanel}${storagePanel}${recognitionPanel}${metricsPanel}</section>`;
  else body = `<section class="status-overview-grid">${queuePanel}${systemPanel}${metricsPanel}${statusDeferredLinkPanel("Traitement STT", "Routage, quotas, diarisation et filtrage sont chargés uniquement à l’ouverture de cet onglet.", "/status?view=processing")}${hasOperation("GET", CONTRACT_PATHS.batchStatus) ? statusDeferredLinkPanel("Batch offline", "Planning, pression et jobs récents sont chargés uniquement à l’ouverture de Status → Batch.", "/status?view=batch") : ""}${statusDeferredLinkPanel("Capture & audio", "Sources, rétention et stockage audio sont chargés uniquement à l’ouverture de cet onglet.", "/status?view=capture")}${hasOperation("GET", CONTRACT_PATHS.sttSelection) ? statusDeferredLinkPanel("Sélection STT", "Le catalogue des modèles et les états de restart sont chargés à la demande.", "/status?view=stt") : ""}</section>`;

  return `<div class="page-head"><div><h1>Status</h1><p>Diagnostic quotidien lisible : signaux essentiels en synthèse, détails structurés dans les sous-onglets. Aucun JSON brut n’est affiché ici.</p></div><div class="actions"><span class="badge ${health?.ok ? "success" : "warn"}">API ${esc(health?.api_version || "—")}</span><button class="btn secondary" id="status-refresh" type="button">Rafraîchir</button><a class="btn ghost" href="/admin" data-link>Administration</a></div></div>${summary}${alerts.length ? `<section class="status-alerts" aria-label="Points d’attention">${alerts.map(([tone,title,detail]) => `<article class="alert ${tone === "error" ? "error" : "warn"}"><strong>${esc(title)}</strong><span>${esc(detail)}</span></article>`).join("")}</section>` : `<div class="alert compact-alert status-all-clear"><strong>Aucune anomalie majeure détectée.</strong><span>Capture, traitement et stockage ne signalent pas de blocage.</span></div>`}${statusTabs(activeView)}${body}`;
}

function bindStatus() {
  document.querySelector("#status-refresh")?.addEventListener("click", () => void refreshRouteInPlace());

  const batchStatuses = BATCH_STATUS_VALUES;
  const persistBatchStatusFiltersInUrl = () => {
    if (typeof location === "undefined" || typeof history === "undefined") return;
    const params = new URLSearchParams(location.search);
    if (params.get("view") !== "batch") return;
    const encoded = batchStatusFilterParam(state.batchStatusFilters);
    if (encoded) params.set("batch_status", encoded);
    else params.delete("batch_status");
    const query = params.toString().replace(/%2C/gi, ",");
    const next = `${location.pathname}${query ? `?${query}` : ""}${location.hash || ""}`;
    history.replaceState(history.state, "", next);
  };
  const applyBatchStatusFilters = () => {
    if (!(state.batchStatusFilters instanceof Set)) state.batchStatusFilters = new Set(DEFAULT_BATCH_STATUS_VALUES);
    let visible = 0;
    document.querySelectorAll("[data-batch-status-row]").forEach(row => {
      const rowStatus = String(row.dataset.batchStatusRow || "").trim().toLowerCase();
      const isVisible = state.batchStatusFilters.has(rowStatus);
      row.hidden = !isVisible;
      row.toggleAttribute?.("hidden", !isVisible);
      row.classList?.toggle("is-filtered-out", !isVisible);
      if (row.style) row.style.display = isVisible ? "" : "none";
      row.setAttribute?.("aria-hidden", isVisible ? "false" : "true");
      if (isVisible) visible += 1;
    });
    document.querySelectorAll("[data-batch-status-filter]").forEach(button => button.setAttribute("aria-pressed", state.batchStatusFilters.has(String(button.dataset.batchStatusFilter || "")) ? "true" : "false"));
    const total = document.querySelectorAll("[data-batch-status-row]").length;
    const count = document.querySelector("#batch-visible-count");
    if (count) count.textContent = `${visible} / ${total}`;
    const emptyNode = document.querySelector("#batch-status-filter-empty");
    if (emptyNode) emptyNode.hidden = visible > 0;
  };
  document.querySelectorAll("[data-batch-status-filter]").forEach(button => button.addEventListener("click", () => {
    const statusName = String(button.dataset.batchStatusFilter || "");
    if (!statusName) return;
    if (!(state.batchStatusFilters instanceof Set)) state.batchStatusFilters = new Set(DEFAULT_BATCH_STATUS_VALUES);
    if (state.batchStatusFilters.has(statusName)) state.batchStatusFilters.delete(statusName);
    else state.batchStatusFilters.add(statusName);
    applyBatchStatusFilters();
    persistBatchStatusFiltersInUrl();
  }));
  document.querySelector(".batch-filter-active")?.addEventListener("click", () => {
    state.batchStatusFilters = new Set(DEFAULT_BATCH_STATUS_VALUES);
    applyBatchStatusFilters();
    persistBatchStatusFiltersInUrl();
  });
  document.querySelector(".batch-filter-all")?.addEventListener("click", () => {
    state.batchStatusFilters = new Set(batchStatuses);
    applyBatchStatusFilters();
    persistBatchStatusFiltersInUrl();
  });
  // Ne jamais dépendre uniquement du markup initial : le filtre courant est
  // réappliqué au DOM à chaque binding de Status → Batch, puis l’URL est
  // canonicalisée afin qu’un F5/rechargement reproduise exactement la vue.
  applyBatchStatusFilters();
  persistBatchStatusFiltersInUrl();
  document.querySelectorAll(".cancel-status-batch").forEach(button => button.addEventListener("click", async () => {
    const batchId = String(button.dataset.batchId || "");
    const batchState = String(button.dataset.batchState || "");
    if (!batchId || !hasOperation("POST", CONTRACT_PATHS.batchCancel)) return;
    const running = ["running", "cancelling"].includes(batchState);
    const confirmed = await confirmAction({
      title: running ? "Arrêter le batch" : "Annuler le batch",
      message: running ? "Demander l’arrêt coopératif de ce traitement ?" : "Annuler ce job pending ?",
      details: running ? "Le job peut rester temporairement en état cancelling jusqu’à la fin de la tranche STT courante. Aucun résultat partiel ne sera publié comme completed." : "Le job pending passera directement à cancelled.",
      confirmLabel: running ? "Demander l’arrêt" : "Annuler",
      destructive: running,
    });
    if (!confirmed) return;
    button.disabled = true;
    try {
      const result = await api.cancelBatchTranscription(batchId);
      if (String(result?.state || "").toLowerCase() === "cancelling") {
        showToast("Arrêt demandé ; Status suivra le job jusqu’à un état terminal.");
        for (let attempt = 0; attempt < 20 && location.pathname === "/status"; attempt += 1) {
          await new Promise(resolve => setTimeout(resolve, 1500));
          const current = await api.batchTranscription(batchId);
          if (["cancelled", "completed", "failed"].includes(String(current?.state || "").toLowerCase())) break;
        }
      } else {
        showToast("Batch annulé.");
      }
      await refreshRouteInPlace();
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    }
  }));

  document.querySelectorAll(".delete-status-batch").forEach(button => button.addEventListener("click", async () => {
    const batchId = String(button.dataset.batchId || "");
    if (!batchId || !hasOperation("DELETE", CONTRACT_PATHS.batchTranscription)) return;
    const confirmed = await confirmAction({
      title: "Retirer ce batch de la file",
      message: "Supprimer ce job batch encore pending ?",
      details: "La session, le transcript live et les documents déjà générés ne sont pas supprimés.",
      confirmLabel: "Retirer de la file",
    });
    if (!confirmed) return;
    button.disabled = true;
    try {
      await api.deletePendingBatchTranscription(batchId);
      showToast("Job batch retiré de la file.");
      await refreshRouteInPlace();
    } catch (err) {
      const message = err?.code === "batch_not_deletable" ? "Ce batch n’est plus pending et ne peut plus être retiré." : err.message;
      showToast(`${message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    }
  }));
  document.querySelectorAll(".select-stt-model").forEach(button => button.addEventListener("click", async event => {
    const target = event.currentTarget;
    const scope = String(target.dataset.scope || "");
    const modelId = String(target.dataset.modelId || "");
    const displayName = String(target.dataset.displayName || modelId);
    if (!["live", "batch"].includes(scope) || !modelId || !hasOperation("PATCH", CONTRACT_PATHS.sttSelection)) return;
    const confirmed = await confirmAction({
      title: `Changer le STT ${sttScopeLabel(scope)}`,
      message: `Utiliser « ${displayName} » pour le scope ${scope} ?`,
      details: "Seul le scope sélectionné sera modifié. Le backend peut demander un redémarrage des services pour appliquer ce choix au daemon.",
      confirmLabel: "Changer le modèle",
    });
    if (!confirmed) return;
    target.disabled = true;
    try {
      const result = await api.setSttSelection(scope, modelId);
      const components = Array.isArray(result?.restart_components) ? result.restart_components.filter(Boolean) : [];
      const restart = result?.restart_required
        ? ` Restart requis${components.length ? ` : ${components.join(", ")}` : "."}`
        : " Sélection appliquée sans restart signalé.";
      showToast(`${displayName} sélectionné pour ${scope}.${restart}`);
      await refreshRouteInPlace();
    } catch (err) {
      let message = err.message;
      if (err?.code === "unknown_stt_model") message = "Ce profil STT n’existe plus. Rafraîchissez le catalogue.";
      else if (err?.code === "stt_model_not_available") message = "Ce profil STT est connu mais indisponible sur cette machine.";
      showToast(`${message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      target.disabled = false;
    }
  }));

  document.querySelectorAll(".status-capture-toggle").forEach(button => button.addEventListener("click", async event => {
    const field = String(event.currentTarget.dataset.field || "");
    if (!["recording_enabled", "live_transcription_preference"].includes(field) || !hasOperation("PATCH", CONTRACT_PATHS.captureState)) return;
    const current = state.captureState || {};
    event.currentTarget.disabled = true;
    try {
      const result = await api.patchCaptureState({ [field]: !Boolean(current[field]) });
      state.captureState = result;
      showToast(field === "recording_enabled"
        ? `Record ${result?.recording_enabled ? "activé" : "désactivé"}. La préférence Live reste inchangée.`
        : `Préférence de transcription live ${result?.live_transcription_preference ? "activée" : "désactivée"}. Record reste inchangé.`);
      await refreshRouteInPlace();
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      event.currentTarget.disabled = false;
    }
  }));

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
}

  return {
    renderStatus,
    bindStatus,
    sttBackendCatalogView,
    diarizationBackendName,
    diarizationBackendCatalogView,
    captureSourcesPanel,
    sttRoutingSummary,
    sessionRoutingStatsSummary,
  };
}
