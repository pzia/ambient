/**
 * Fonctionnalités Interlocuteurs : profils, doublons, maintenance et reconnaissance speaker.
 *
 * Les dépendances runtime sont injectées par app.js afin de garder ce module
 * indépendant du boot de l'application et simple à tester/extraire davantage.
 */
export function createSpeakersFeature({
  api,
  state,
  hasOperation,
  esc,
  errorBox,
  empty,
  paginationControls,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  refreshRouteInPlace,
  render,
  apiItems,
  loadAllSpeakerProfiles,
  loadAllSpeakerAssignments,
  loadAssignableSpeakerProfiles,
  endActivePreview,
  adminJson,
  confirmAction,
  promptText,
  fmtDate,
  fmtDuration,
  formatConfidence,
  statusLabel,
  iconAction,
  speechItem,
  relativeTimestamp,
}) {

async function renderSpeakers() {
  const params = Object.fromEntries(new URLSearchParams(location.search));
  const legacySection = params.status === "duplicates" ? "duplicates" : params.status === "legacy-prune" ? "maintenance" : params.status === "recognition" ? "recognition" : "profiles";
  const section = ["profiles", "duplicates", "maintenance", "recognition"].includes(params.view) ? params.view : legacySection;
  const profileStatus = ["unknown", "confirmed", "rejected", "merged"].includes(params.status) ? params.status : "";
  const profileLimit = Math.min(100, Math.max(20, Number(params.limit || 60)));
  const profileOffset = Math.max(0, Number(params.offset || 0));
  const apiStatus = ["unknown", "confirmed", "rejected"].includes(profileStatus) ? profileStatus : undefined;

  let profilesData = { items: [], page: { limit: profileLimit, offset: profileOffset, total: 0 } };
  if (section === "profiles") {
    if (profileStatus === "merged") {
      const all = await loadAllSpeakerProfiles();
      const merged = all.filter(profile => profile.merged_into_profile_id != null || profile.status === "merged");
      profilesData = { items: merged.slice(profileOffset, profileOffset + profileLimit), page: { limit: profileLimit, offset: profileOffset, total: merged.length } };
    } else {
      profilesData = await api.speakers({ limit: profileLimit, offset: profileOffset, status: apiStatus });
    }
  }

  let duplicates = [];
  let duplicatesError = null;
  if (section === "duplicates" && hasOperation("GET", "/api/v1/speaker-duplicate-candidates")) {
    try { duplicates = apiItems(await api.duplicateSpeakerCandidates(100), "items", "candidates"); } catch (err) { duplicatesError = err; }
  }

  let pruneCandidates = [];
  let pruneError = null;
  if (section === "maintenance" && hasOperation("GET", "/api/v1/speaker-prune-candidates")) {
    try { pruneCandidates = apiItems(await api.legacySpeakerPruneCandidates(), "candidates"); } catch (err) { pruneError = err; }
  }

  let recognitionStatus = null;
  let recognitionError = null;
  if ((section === "recognition" || (section === "maintenance" && hasOperation("POST", "/api/v1/speaker-recognition/reset"))) && hasOperation("GET", "/api/v1/speaker-recognition/status")) {
    try { recognitionStatus = await api.speakerRecognitionStatus(); } catch (err) { recognitionError = err; }
  }

  state.speakersStale = false;
  const items = profilesData.items || [];
  const profileFilters = [["", "Tous"], ["confirmed", "Identifiés"], ["unknown", "Inconnus"], ["rejected", "Rejetés"], ["merged", "Fusionnés"]];
  const sectionTabs = [
    ["profiles", "Profils"],
    ["duplicates", "Doublons"],
    ...((hasOperation("GET", "/api/v1/speaker-prune-candidates") || hasOperation("POST", "/api/v1/speaker-recognition/reset")) ? [["maintenance", "Maintenance"]] : []),
    ...(hasOperation("GET", "/api/v1/speaker-recognition/status") ? [["recognition", "Reconnaissance"]] : []),
  ];
  let body = "";
  if (section === "duplicates") body = duplicatesError ? duplicateCandidatesErrorPanel(duplicatesError) : duplicateCandidatesPanel(duplicates);
  else if (section === "maintenance") {
    const prune = hasOperation("GET", "/api/v1/speaker-prune-candidates") ? (pruneError ? legacyPruneErrorPanel(pruneError) : legacyPrunePanel(pruneCandidates)) : "";
    const reset = hasOperation("POST", "/api/v1/speaker-recognition/reset") ? speakerLearningResetPanel(recognitionStatus, recognitionError) : "";
    body = `${prune}${reset}`;
  }
  else if (section === "recognition") body = recognitionError ? speakerRecognitionErrorPanel(recognitionError) : speakerRecognitionPanel(recognitionStatus);
  else body = `<nav class="filter-pills" id="speaker-filter-pills" aria-label="Filtrer les profils par statut">${profileFilters.map(([value, label]) => `<button class="filter-pill" type="button" data-status="${esc(value)}" aria-pressed="${profileStatus === value || (!profileStatus && !value)}">${esc(label)}</button>`).join("")}</nav><div class="grid cards">${items.length ? items.map(profileCard).join("") : empty("Aucun profil.")}</div>${paginationControls(profilesData.page, "/speakers", { view: "profiles", status: profileStatus })}`;

  return `
    <div class="page-head"><div><h1>Interlocuteurs</h1><p>Profils globaux, doublons, maintenance et reconnaissance. Les speakers session-local restent gérés depuis leurs sessions.</p></div>${hasOperation("GET", "/api/v1/speaker-operations") ? `<div class="actions"><a class="btn secondary" href="/speaker-operations" data-link>Historique des corrections</a></div>` : ""}</div>
    <div class="alert compact-alert speakers-refresh-banner" id="speakers-refresh-banner" hidden><div class="actions" style="justify-content:space-between"><span>De nouvelles données interlocuteurs sont disponibles.</span><button class="btn small" id="refresh-speakers" type="button">Actualiser</button></div></div>
    <nav class="section-tabs" aria-label="Sections interlocuteurs">${sectionTabs.map(([value,label]) => `<a href="/speakers?view=${esc(value)}" data-link aria-current="${section === value ? "page" : "false"}">${esc(label)}</a>`).join("")}<a href="/speaker-operations" data-link>Historique</a></nav>
    ${body}`;
}


function speakerRecognitionErrorPanel(err) {
  return `<section class="panel"><div class="panel__head"><h2>Reconnaissance speaker</h2><span class="badge warn">Indisponible</span></div><div class="panel__body">${errorBox(err, "Impossible de lire l’état de reconnaissance speaker")}</div></section>`;
}

function speakerRecognitionPanel(status = {}) {
  const neural = status?.neural || {};
  const calibrations = Array.isArray(status?.calibrations) ? status.calibrations : [];
  const models = Array.isArray(status?.models) ? status.models : [];
  const unresolved = Array.isArray(status?.unresolved_models) ? status.unresolved_models : [];
  const neuralReady = Boolean(neural.ready);
  const modelName = neural.model || neural.model_id || "wespeaker-resnet34";
  return `<section class="panel speaker-recognition-panel">
    <div class="panel__head"><div><h2>Reconnaissance speaker</h2><p class="muted">Moteur portable/neural, calibration locale et reindex des samples persistants.</p></div><span class="badge ${neuralReady ? "success" : "neutral"}">${esc(status?.backend || "—")}</span></div>
    <div class="panel__body">
      <div class="recognition-summary">
        <div class="kpi"><strong>${esc(status?.backend || "—")}</strong><span>backend actif</span></div>
        <div class="kpi"><strong>${esc(status?.portable_model || "—")}</strong><span>modèle portable</span></div>
        <div class="kpi"><strong>${neuralReady ? "Prêt" : "Non prêt"}</strong><span>moteur neural</span></div>
        <div class="kpi"><strong>${esc(calibrations.length)}</strong><span>calibration(s)</span></div>
      </div>
      <div class="alert compact-alert ${neuralReady ? "" : "warn"}">
        <strong>Neural ${neuralReady ? "disponible" : "non disponible"}.</strong>
        ${neuralReady ? `Modèle ${esc(modelName)} prêt.` : esc(neural.install_hint || "Le modèle doit être installé/caché explicitement côté backend.")}
        Aucun téléchargement de modèle n’est déclenché par cette UI.
      </div>
      <div class="grid two recognition-forms">
        <form class="tool-form" id="speaker-benchmark-form">
          <h3>Benchmark / calibration</h3>
          <div class="field"><label for="speaker-benchmark-model">Modèle</label><input class="input" id="speaker-benchmark-model" name="model" value="${esc(modelName)}" /></div>
          <label class="inline-check"><input type="checkbox" name="persist" checked /> Persister la calibration recommandée</label>
          <div class="actions"><button class="btn secondary" type="submit">Lancer le benchmark</button></div>
        </form>
        <form class="tool-form" id="speaker-reindex-form">
          <h3>Reindex neural</h3>
          <div class="field"><label for="speaker-reindex-model">Modèle</label><input class="input" id="speaker-reindex-model" name="model" value="${esc(modelName)}" /></div>
          <div class="field"><label for="speaker-reindex-limit">Limite</label><input class="input" id="speaker-reindex-limit" name="limit" type="number" min="1" max="5000" value="500" /></div>
          <div class="actions"><button class="btn secondary" id="speaker-reindex-dry-run" type="submit">Prévisualiser</button><button class="btn danger" id="speaker-reindex-confirm" type="button" disabled>Exécuter le reindex</button></div>
        </form>
      </div>
      <div class="recognition-result" id="speaker-recognition-result" hidden aria-live="polite"></div>
      <details class="tool-details"><summary>Détails publiés par le backend</summary><div class="grid two"><div><h3>Modèles</h3><pre class="json-view">${adminJson(models)}</pre></div><div><h3>Observations non résolues</h3><pre class="json-view">${adminJson(unresolved)}</pre></div></div><h3>Calibrations</h3><pre class="json-view">${adminJson(calibrations)}</pre></details>
    </div>
  </section>`;
}

function legacyPruneErrorPanel(err) {
  return `<section class="panel"><div class="panel__head"><h2>Nettoyer les anciens profils</h2><span class="badge warn">Indisponible</span></div><div class="panel__body"><div class="alert error"><strong>Impossible de charger les candidats.</strong><p>${esc(err?.message || "Erreur API")}</p>${err?.requestId ? `<div class="meta"><span class="code">request_id: ${esc(err.requestId)}</span></div>` : ""}</div></div></section>`;
}

function legacyPrunePanel(candidates) {
  const safe = candidates.filter(candidate => candidate.safe !== false);
  return `<section class="panel legacy-prune-panel" id="legacy-prune-panel"><div class="panel__head"><div><h2>Nettoyer les anciens profils</h2><p class="muted">Profils unknown historiques parasites. Dry-run obligatoire avant toute suppression.</p></div><span class="badge neutral">${esc(candidates.length)} candidat(s)</span></div><div class="panel__body"><div class="alert warn"><strong>Purge contrôlée.</strong> Les profils nommés/confirmés, attributions humaines et profils référencés par une opération auditée sont protégés. Les preuves acoustiques récupérables sont conservées comme observations session-local.</div>${candidates.length ? `<div class="prune-list">${candidates.map(candidate => `<label class="prune-row"><input class="prune-candidate" type="checkbox" value="${esc(candidate.id)}" ${candidate.safe === false ? "disabled" : "checked"}/><span><strong>Profil #${esc(candidate.id)}</strong><span class="meta"><span>${esc(candidate.segment_count)} segment(s)</span><span>${esc(candidate.embedding_count)} embedding(s)</span><span>${esc(candidate.human_segment_count)} attribution(s) humaine(s)</span><span>${esc(candidate.operation_count)} opération(s) auditée(s)</span></span></span><span class="badge ${candidate.safe === false ? "warn" : "neutral"}">${candidate.safe === false ? "protégé" : "éligible"}</span></label>`).join("")}</div><div class="actions prune-actions"><button class="btn secondary" id="prune-dry-run" type="button" ${safe.length ? "" : "disabled"}>Prévisualiser la purge</button><button class="btn danger" id="prune-confirm" type="button" disabled>Confirmer la purge</button></div><pre class="api-json" id="prune-result" hidden></pre>` : `<p class="muted">Aucun profil legacy éligible à la purge.</p>`}</div></section>`;
}

function speakerLearningResetPanel(status = {}, error = null) {
  if (error) return `<section class="panel speaker-reset-panel"><div class="panel__head"><div><h2>Réinitialisation de l’apprentissage</h2><p class="muted">Oublier les empreintes acoustiques sans toucher aux transcripts.</p></div><span class="badge warn">Statut indisponible</span></div><div class="panel__body">${errorBox(error, "Impossible de lire l’état de reconnaissance")}</div></section>`;
  const generation = Number(status?.learning_generation ?? 0);
  const historicalExcluded = Number(status?.historical_samples_excluded ?? 0);
  const lastReset = status?.last_reset || null;
  return `<section class="panel speaker-reset-panel" id="speaker-learning-reset-panel">
    <div class="panel__head"><div><h2>Réinitialisation de l’apprentissage</h2><p class="muted">CCR-039 · frontière globale d’apprentissage speaker. Dry-run obligatoire avant exécution.</p></div><span class="badge neutral">génération ${esc(generation)}</span></div>
    <div class="panel__body">
      <div class="grid two">
        <article class="tool-form"><h3>Conserver les noms, oublier les empreintes</h3><p>Réinitialise les preuves acoustiques, calibrations et index tout en conservant profils, noms et décisions humaines.</p><div class="actions"><button class="btn secondary speaker-reset-preview" type="button" data-scope="acoustic">Prévisualiser le reset acoustique</button><button class="btn danger speaker-reset-confirm" type="button" data-scope="acoustic" disabled>Exécuter</button></div></article>
        <article class="tool-form"><h3>Reset total</h3><p>Inclut le reset acoustique puis retire aussi les identités et affectations actives. Sessions, texte, audio, documents/PJ et batchs sont conservés.</p><div class="actions"><button class="btn secondary speaker-reset-preview" type="button" data-scope="full">Prévisualiser le reset total</button><button class="btn danger speaker-reset-confirm" type="button" data-scope="full" disabled>Exécuter le reset total</button></div></article>
      </div>
      <div class="meta"><span>${esc(historicalExcluded)} sample(s) historique(s) exclus de l’apprentissage</span>${lastReset ? `<span>Dernier reset : ${esc(fmtDate(lastReset.completed_at || lastReset.created_at || lastReset.at))}</span>` : "<span>Aucun reset publié</span>"}</div>
      <div class="recognition-result" id="speaker-reset-result" hidden aria-live="polite"></div>
      <div class="alert compact-alert"><strong>Important.</strong> Un reindex standard ne réinjecte pas les samples d’une génération antérieure après ce reset. Aucun restart n’est requis par API 1.20.</div>
    </div>
  </section>`;
}

function duplicateCandidatesErrorPanel(err) {
  const request = err?.requestId ? `<div class="meta"><span class="code">request_id: ${esc(err.requestId)}</span></div>` : "";
  return `<section class="panel duplicate-panel"><div class="panel__head"><div><h2>Doublons probables</h2><p class="muted">Cette vue est indépendante de la gestion courante des interlocuteurs.</p></div><span class="badge warn">Indisponible</span></div><div class="panel__body"><div class="alert error"><strong>Impossible de charger les doublons probables.</strong><p>${esc(err?.message || "Erreur API")}</p>${request}<p class="muted">Les profils restent accessibles via Tous / Inconnus / Identifiés / Rejetés / Fusionnés.</p></div></div></section>`;
}

function duplicateCandidatesPanel(candidates) {
  return `<section class="panel duplicate-panel"><div class="panel__head"><div><h2>Doublons probables</h2><p class="muted">Suggestions de revue uniquement : aucune fusion n’est automatique.</p></div><span class="badge neutral">${esc(candidates.length)}</span></div><div class="panel__body">${candidates.length ? `<div class="duplicate-list">${candidates.map(duplicateCandidateRow).join("")}</div>` : empty("Aucun doublon probable signalé par le backend.")}</div></section>`;
}

function duplicateCandidateRow(candidate) {
  const sourceId = Number(candidate.profile_a_id ?? candidate.source_profile_id ?? 0);
  const targetId = Number(candidate.profile_b_id ?? candidate.target_profile_id ?? 0);
  const sourceName = candidate.profile_a_name || candidate.source_display_name || `Profil #${sourceId}`;
  const targetName = candidate.profile_b_name || candidate.target_display_name || `Profil #${targetId}`;
  const combined = candidate.combined_score ?? candidate.similarity ?? candidate.acoustic_score;
  const modelScores = Array.isArray(candidate.model_scores) ? candidate.model_scores : [];
  return `<article class="duplicate-row"><div class="duplicate-row__profiles"><a href="/speakers/${esc(sourceId)}" data-link><strong>${esc(sourceName)}</strong> <span class="muted">#${esc(sourceId)}</span></a><span aria-hidden="true">→</span><a href="/speakers/${esc(targetId)}" data-link><strong>${esc(targetName)}</strong> <span class="muted">#${esc(targetId)}</span></a></div><div><div class="meta"><span>score ${esc(formatConfidence(combined))}</span><span>acoustique ${esc(formatConfidence(candidate.acoustic_score))}</span>${candidate.text_score != null ? `<span>texte ${esc(formatConfidence(candidate.text_score))}</span>` : ""}<span>${esc(candidate.device_count ?? candidate.source_devices ?? "—")} device(s)</span>${candidate.session_count != null ? `<span>${esc(candidate.session_count)} session(s)</span>` : ""}${candidate.evidence_count != null ? `<span>${esc(candidate.evidence_count)} preuve(s)</span>` : ""}</div>${modelScores.length ? `<details class="duplicate-evidence"><summary>Preuves multi-modèles</summary><pre class="json-view">${adminJson(modelScores)}</pre></details>` : ""}</div><div class="actions"><a class="btn small ghost" href="/speakers/${esc(sourceId)}" data-link>Examiner source</a><button class="btn small secondary merge-duplicate-candidate" type="button" data-source-id="${esc(sourceId)}" data-target-id="${esc(targetId)}" data-source-name="${esc(sourceName)}" data-target-name="${esc(targetName)}">Fusionner source → cible</button></div></article>`;
}

function profileCard(p) {
  const merged = p.merged_into_profile_id != null || p.status === "merged";
  const cls = p.status === "confirmed" ? "success" : p.status === "rejected" || merged ? "neutral" : "warn";
  return `<article class="speaker-card">
    <div class="actions" style="justify-content:space-between"><h3>${esc(p.display_name || `Profil #${p.id}`)}</h3><span class="badge ${cls}">${esc(merged ? "Fusionné" : statusLabel(p.status))}</span></div>
    ${p.merged_into_profile_id != null ? `<p class="muted">Fusionné vers le profil <a href="/speakers/${esc(p.merged_into_profile_id)}" data-link>#${esc(p.merged_into_profile_id)}</a>.</p>` : ""}
    <div class="kpis"><div class="kpi"><strong>${esc(p.embedding_count ?? 0)}</strong><span>références</span></div><div class="kpi"><strong>${esc(p.session_count ?? 0)}</strong><span>sessions</span></div><div class="kpi"><strong>#${esc(p.id)}</strong><span>profil</span></div></div>
    <div class="meta"><span>Consentement : ${esc(p.consent_status || "—")}</span><span>Mis à jour ${esc(fmtDate(p.updated_at))}</span></div>
    <div class="actions" style="margin-top:.85rem"><a class="btn small secondary" href="/speakers/${p.id}" data-link>Ouvrir</a>${merged ? "" : `<button class="btn small rename-speaker" type="button" data-id="${esc(p.id)}" data-name="${esc(p.display_name || "")}">Nommer / confirmer</button>`}</div>
  </article>`;
}

function bindSpeakers() {
  document.querySelectorAll(".filter-pill").forEach(button => button.addEventListener("click", () => {
    const status = button.dataset.status || "";
    history.pushState({}, "", `/speakers?view=profiles${status ? `&status=${encodeURIComponent(status)}` : ""}`);
    render();
  }));
  document.querySelector("#refresh-speakers")?.addEventListener("click", () => {
    state.speakersStale = false;
    void refreshRouteInPlace();
  });
  const recognitionResult = document.querySelector("#speaker-recognition-result");
  const showRecognitionResult = (value) => {
    if (!recognitionResult) return;
    recognitionResult.hidden = false;
    recognitionResult.innerHTML = `<pre class="json-view">${adminJson(value)}</pre>`;
  };
  document.querySelector("#speaker-benchmark-form")?.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector('button[type="submit"]');
    const data = new FormData(form);
    const model = String(data.get("model") || "").trim();
    const persist = Boolean(data.get("persist"));
    submit.disabled = true;
    try {
      const result = await api.benchmarkSpeakerRecognition({ ...(model ? { model } : {}), persist });
      showRecognitionResult(result);
      showToast(result?.sufficient === false ? "Benchmark terminé, mais les données sont insuffisantes pour une calibration robuste." : "Benchmark speaker terminé.");
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    } finally { submit.disabled = false; }
  });
  let speakerReindexDryRunSignature = "";
  document.querySelector("#speaker-reindex-form")?.addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const model = String(data.get("model") || "").trim();
    const limit = Math.max(1, Math.min(5000, Number(data.get("limit") || 500)));
    const button = document.querySelector("#speaker-reindex-dry-run");
    button.disabled = true;
    try {
      const result = await api.reindexSpeakerSamples({ ...(model ? { model } : {}), limit, dry_run: true });
      showRecognitionResult(result);
      speakerReindexDryRunSignature = JSON.stringify({ model, limit });
      const confirm = document.querySelector("#speaker-reindex-confirm");
      if (confirm) { confirm.disabled = false; confirm.dataset.model = model; confirm.dataset.limit = String(limit); }
      showToast("Dry-run du reindex terminé. Vérifie le résultat avant exécution.");
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    } finally { button.disabled = false; }
  });
  document.querySelector("#speaker-reindex-form")?.addEventListener("input", () => {
    const confirm = document.querySelector("#speaker-reindex-confirm");
    if (confirm) confirm.disabled = true;
    speakerReindexDryRunSignature = "";
  });
  document.querySelector("#speaker-reindex-confirm")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    const model = String(button.dataset.model || "");
    const limit = Math.max(1, Math.min(5000, Number(button.dataset.limit || 500)));
    if (!speakerReindexDryRunSignature || speakerReindexDryRunSignature !== JSON.stringify({ model, limit })) return;
    if (!await confirmAction({ title: "Exécuter le reindex neural", message: `Recalculer jusqu’à ${limit} sample(s) persistants ?`, details: "Aucun profil n’est fusionné et aucune identité n’est attribuée automatiquement.", confirmLabel: "Exécuter" })) return;
    button.disabled = true;
    try {
      const result = await api.reindexSpeakerSamples({ ...(model ? { model } : {}), limit, dry_run: false });
      showRecognitionResult(result);
      speakerReindexDryRunSignature = "";
      showToast("Reindex neural terminé.");
      void refreshRouteInPlace();
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    }
  });

  const selectedPruneIds = () => [...document.querySelectorAll(".prune-candidate:checked")].map(input => Number(input.value)).filter(Boolean);
  document.querySelector("#prune-dry-run")?.addEventListener("click", async event => {
    const ids = selectedPruneIds(); if (!ids.length) return showToast("Sélectionne au moins un profil.", true);
    const button = event.currentTarget; button.disabled = true;
    try {
      const result = await api.pruneLegacySpeakerProfiles(ids, true);
      const output = document.querySelector("#prune-result");
      if (output) { output.hidden = false; output.textContent = JSON.stringify(result, null, 2); }
      const confirmButton = document.querySelector("#prune-confirm");
      if (confirmButton) { confirmButton.disabled = false; confirmButton.dataset.profileIds = ids.join(","); }
      showToast("Dry-run terminé. Vérifie le résultat avant confirmation.");
    } catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); }
    finally { button.disabled = false; }
  });
  document.querySelectorAll(".prune-candidate").forEach(input => input.addEventListener("change", () => { const confirmButton = document.querySelector("#prune-confirm"); if (confirmButton) { confirmButton.disabled = true; confirmButton.dataset.profileIds = ""; } const output=document.querySelector("#prune-result"); if (output) output.hidden=true; }));
  document.querySelector("#prune-confirm")?.addEventListener("click", async event => {
    const button = event.currentTarget; const ids = String(button.dataset.profileIds || "").split(",").map(Number).filter(Boolean);
    if (!ids.length) return;
    if (!await confirmAction({ title: "Purger les profils legacy", message: `Purger ${ids.length} profil(s) après le dry-run ?`, details: "Les profils protégés restent intacts et les segments restent dans les transcripts.", confirmLabel: "Purger", destructive: true })) return;
    button.disabled = true;
    try { await api.pruneLegacySpeakerProfiles(ids, false); showToast(`${ids.length} profil(s) legacy traité(s).`); void refreshRouteInPlace(); }
    catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled=false; }
  });
  const resetOutput = document.querySelector("#speaker-reset-result");
  const clearSpeakerResetPreview = () => {
    document.querySelectorAll(".speaker-reset-confirm").forEach(button => { button.disabled = true; delete button.dataset.previewSignature; });
    if (resetOutput) { resetOutput.hidden = true; resetOutput.innerHTML = ""; }
  };
  document.querySelectorAll(".speaker-reset-preview").forEach(button => button.addEventListener("click", async () => {
    const scope = button.dataset.scope === "full" ? "full" : "acoustic";
    clearSpeakerResetPreview();
    button.disabled = true;
    beginUiInteraction(`speaker-reset-${scope}-preview`);
    try {
      const result = await api.resetSpeakerRecognition(scope, true);
      if (resetOutput) { resetOutput.hidden = false; resetOutput.innerHTML = `<pre class="json-view">${adminJson(result)}</pre>`; }
      const confirmButton = document.querySelector(`.speaker-reset-confirm[data-scope="${scope}"]`);
      if (confirmButton) { confirmButton.disabled = false; confirmButton.dataset.previewSignature = JSON.stringify({ scope, generation_before: result?.generation_before, generation_after: result?.generation_after }); }
      showToast(scope === "full" ? "Dry-run du reset total terminé." : "Dry-run du reset acoustique terminé.");
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    } finally {
      button.disabled = false;
      endUiInteraction(`speaker-reset-${scope}-preview`, { flush: false });
    }
  }));
  document.querySelectorAll(".speaker-reset-confirm").forEach(button => button.addEventListener("click", async () => {
    const scope = button.dataset.scope === "full" ? "full" : "acoustic";
    if (!button.dataset.previewSignature) return;
    const full = scope === "full";
    const confirmed = await confirmAction({
      title: full ? "Réinitialisation totale des locuteurs" : "Réinitialiser l’apprentissage acoustique",
      message: full ? "Oublier les empreintes ET les identités/affectations actives ?" : "Oublier toutes les empreintes acoustiques et repartir sur une nouvelle génération d’apprentissage ?",
      details: full ? "Les sessions, transcripts, audios, documents/PJ et batch transcripts restent conservés. Les profils antérieurs deviennent inactifs." : "Les profils, noms et décisions humaines sont conservés. Les anciennes preuves acoustiques ne seront plus éligibles au reindex standard.",
      confirmLabel: full ? "Oublier identités et empreintes" : "Oublier les empreintes",
      destructive: true,
    });
    if (!confirmed) return;
    button.disabled = true;
    beginUiInteraction(`speaker-reset-${scope}`);
    try {
      const result = await api.resetSpeakerRecognition(scope, false);
      if (resetOutput) { resetOutput.hidden = false; resetOutput.innerHTML = `<pre class="json-view">${adminJson(result)}</pre>`; }
      showToast(full ? "Reset total des locuteurs terminé." : "Apprentissage acoustique réinitialisé.");
      state.pendingInvalidations.add("speakers.changed");
      endUiInteraction(`speaker-reset-${scope}`, { flush: false });
      void refreshRouteInPlace();
    } catch (err) {
      button.disabled = false;
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      endUiInteraction(`speaker-reset-${scope}`, { flush: false });
    }
  }));

  document.querySelectorAll(".rename-speaker").forEach(btn => btn.addEventListener("click", () => quickRenameSpeaker(Number(btn.dataset.id), btn.dataset.name)));
  document.querySelectorAll(".merge-duplicate-candidate").forEach(button => button.addEventListener("click", async () => {
    const sourceId = Number(button.dataset.sourceId || 0);
    const targetId = Number(button.dataset.targetId || 0);
    if (!sourceId || !targetId) return;
    const sourceName = button.dataset.sourceName || `Profil #${sourceId}`;
    const targetName = button.dataset.targetName || `Profil #${targetId}`;
    if (!await confirmAction({ title: "Fusionner les profils", message: `Fusionner « ${sourceName} » vers « ${targetName} » ?`, details: "La suggestion n’est pas autoritaire. Le profil source reste auditable et l’opération est annulable tant que le backend la considère sûre.", confirmLabel: "Fusionner" })) return;
    button.disabled = true;
    beginUiInteraction("duplicate-merge");
    try {
      await api.mergeSpeaker(sourceId, targetId);
      state.pendingInvalidations.add("speakers.changed");
      showToast(`Fusion ${sourceName} → ${targetName} effectuée.`);
      endUiInteraction("duplicate-merge", { flush: false });
      void refreshRouteInPlace();
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
      endUiInteraction("duplicate-merge", { flush: false });
    }
  }));
}

async function renderSpeaker(id) {
  const [p, samples, profiles, assignmentsData] = await Promise.all([
    api.speaker(id),
    api.speakerSamples(id, 20),
    hasOperation("POST", "/api/v1/speakers/{profile_id}/merge") ? loadAssignableSpeakerProfiles() : Promise.resolve([]),
    hasOperation("GET", "/api/v1/speakers/{profile_id}/assignments") ? loadAllSpeakerAssignments(id).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
  ]);
  const merged = p.merged_into_profile_id != null || p.status === "merged";
  const mergeTargets = apiItems(profiles, "profiles").filter(target => target.id !== id && target.merged_into_profile_id == null && target.status !== "merged");
  const assignments = apiItems(assignmentsData, "assignments");
  return `
    <div class="page-head"><div><a href="/speakers" data-link>← Interlocuteurs</a><h1>${esc(p.display_name || `Profil #${id}`)}</h1><p>Profil global #${esc(id)} · ${esc(merged ? "Fusionné" : statusLabel(p.status || "unknown"))}</p></div><div class="actions">${merged ? "" : `<button class="btn" id="rename-current-speaker" type="button">Nommer / confirmer</button>`}${hasOperation("POST", "/api/v1/speakers/{profile_id}/merge") && !merged && mergeTargets.length ? `<button class="btn secondary" id="merge-current-speaker" type="button">Fusionner vers…</button>` : ""}</div></div>
    ${p.merged_into_profile_id != null ? `<div class="alert"><strong>Profil fusionné.</strong> Ce profil reste auditable et pointe vers <a href="/speakers/${esc(p.merged_into_profile_id)}" data-link>le profil #${esc(p.merged_into_profile_id)}</a>.</div>` : ""}
    <div class="grid two">
      <section class="panel"><div class="panel__head"><h2>Extraits associés</h2><span class="badge neutral">${esc(samples.items?.length || 0)} affiché(s)</span></div><div class="panel__body">${samples.items?.length ? samples.items.map(sampleCard).join("") : empty("Aucun extrait disponible.")}</div></section>
      <aside class="panel"><div class="panel__head"><h2>Profil</h2></div><div class="panel__body"><div class="grid"><div><strong>Statut</strong><div>${esc(merged ? "Fusionné" : statusLabel(p.status || "unknown"))}</div></div><div><strong>Consentement</strong><div>${esc(p.consent_status || "—")}</div></div><div><strong>Références acoustiques</strong><div>${esc(p.embedding_count ?? "—")}</div></div><div><strong>Sessions</strong><div>${esc(p.session_count ?? "—")}</div></div><div><strong>Dernière référence</strong><div>${esc(fmtDate(p.last_embedding_at))}</div></div>${p.merged_into_profile_id != null ? `<div><strong>Fusionné vers</strong><div><a href="/speakers/${esc(p.merged_into_profile_id)}" data-link>#${esc(p.merged_into_profile_id)}</a></div></div>` : ""}</div>${hasOperation("GET", "/api/v1/speakers/{profile_id}/assignments") ? `<div class="speaker-assignment-summary"><strong>Affectations actives</strong><p class="muted">${esc(assignments.length)} affectation(s) chargée(s). Provenance, contraintes et preview sont exposées par API 1.11.</p></div>` : `<div class="contract-gap"><strong>Affectations complètes</strong><p>Non disponibles avec ce contrat API.</p></div>`}</div></aside>
    </div>
    ${hasOperation("GET", "/api/v1/speakers/{profile_id}/assignments") ? `<section class="panel speaker-assignments-panel"><div class="panel__head"><div><h2>Présence dans les sessions</h2><p class="muted">Inventaire contractuel des affectations actives de ce profil.</p></div><span class="badge neutral">${esc(assignmentsData?.page?.total ?? assignments.length)}</span></div><div class="panel__body compact-list">${assignments.length ? assignments.map(a => `<article class="assignment-row"><div><strong><a href="/sessions/${esc(a.session_id)}" data-link>${esc(a.session_title || `Session #${a.session_id}`)}</a></strong><div class="meta"><span>${esc(a.speaker_cluster)}</span><span>${esc(a.segment_count)} segment(s)</span><span>${esc(fmtDuration(a.duration_ms))}</span><span>${esc(a.provenance || "—")}</span>${a.methods?.length ? `<span>${esc(a.methods.join(", "))}</span>` : ""}</div>${a.constraints?.length ? `<div class="assignment-constraints">${a.constraints.map(c => `<span class="badge warn">${esc(c.reason || "contrainte")}</span>`).join("")}</div>` : ""}</div><div class="actions">${a.preview_available && a.sample_ids?.length ? `<button class="btn small ghost play-assignment-sample" type="button" data-session-id="${esc(a.session_id)}" data-sample-id="${esc(a.sample_ids[0])}">▶ Écouter</button>` : ""}<a class="btn small secondary" href="/sessions/${esc(a.session_id)}" data-link>Ouvrir</a></div><audio class="assignment-preview-audio" controls hidden preload="none"></audio></article>`).join("") : `<p class="muted">Aucune affectation active.</p>`}</div></section>` : ""}
    ${hasOperation("POST", "/api/v1/speakers/{profile_id}/merge") && !merged ? mergeSpeakerDialog(id, mergeTargets) : ""}`;
}

function mergeSpeakerDialog(sourceProfileId, targets) {
  return `<dialog id="merge-speaker-dialog"><form id="merge-speaker-form"><div class="dialog__head"><h2>Fusionner le profil #${esc(sourceProfileId)}</h2></div><div class="dialog__body"><div class="alert warn"><strong>Opération structurante.</strong> Le profil source ne sera pas supprimé : il restera auditable et la fusion pourra être annulée tant que le backend la considère sûre.</div><div class="field"><label for="merge-target-profile">Profil cible</label><select class="select" id="merge-target-profile" name="target_profile_id" required>${targets.map(p => `<option value="${esc(p.id)}">${esc(p.display_name || `Profil #${p.id}`)} · #${esc(p.id)}</option>`).join("")}</select></div></div><div class="dialog__foot"><button type="button" class="btn ghost" id="cancel-merge-speaker">Annuler</button><button class="btn danger" type="submit">Fusionner</button></div></form></dialog>`;
}

function sampleCard(s) {
  return speechItem({
    variant: "profile",
    className: "search-hit",
    timeHtml: `<time>${esc(relativeTimestamp(s.started_at_ms))}</time>`,
    speakerHtml: `<span class="utterance__speaker">${esc(s.speaker_display || s.speaker_cluster || "Interlocuteur")}</span>`,
    text: s.text || "",
    contextHtml: `<div class="speech-item__evidence meta"><a href="/sessions/${esc(s.session_id)}" data-link>${esc(s.session_title || `Session #${s.session_id}`)}</a><span>${esc(fmtDate(s.session_started_at))}</span><span>confiance ${esc(formatConfidence(s.speaker_confidence))}</span><span>${esc(s.speaker_match_method || "méthode inconnue")}</span></div>`,
    rowActionsHtml: iconAction({ label: "Ouvrir la session", iconName: "open", href: `/sessions/${s.session_id}` }),
  });
}

function bindSpeaker(id) {
  document.querySelectorAll(".play-assignment-sample").forEach(button => button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await endActivePreview({ silent: true });
      const lease = await api.startAudioPreview(Number(button.dataset.sessionId || 0), Number(button.dataset.sampleId || 0));
      state.activePreviewId = lease.preview_id;
      const audio = button.closest(".assignment-row")?.querySelector(".assignment-preview-audio");
      if (audio) { audio.src = lease.audio_url; audio.hidden = false; audio.addEventListener("ended", () => void endActivePreview({ silent: true }), { once: true }); await audio.play(); }
    } catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); }
    finally { button.disabled = false; }
  }));
  document.querySelector("#rename-current-speaker")?.addEventListener("click", () => quickRenameSpeaker(id, document.querySelector("h1")?.textContent || ""));
  const dialog = document.querySelector("#merge-speaker-dialog");
  document.querySelector("#merge-current-speaker")?.addEventListener("click", () => dialog?.showModal());
  document.querySelector("#cancel-merge-speaker")?.addEventListener("click", () => dialog?.close());
  document.querySelector("#merge-speaker-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const targetProfileId = Number(new FormData(event.currentTarget).get("target_profile_id") || 0);
    if (!targetProfileId) return;
    if (!await confirmAction({ title: "Fusionner les profils", message: `Fusionner les données actives du profil #${id} vers le profil #${targetProfileId} ?`, details: "Le profil source reste auditable.", confirmLabel: "Fusionner" })) return;
    const submit = event.currentTarget.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const result = await api.mergeSpeaker(id, targetProfileId);
      dialog?.close();
      showToast(`Fusion réalisée. Opération ${result.operation_id}.`);
      void refreshRouteInPlace();
    } catch (err) {
      const friendly = err.code === "speaker_merge_same_profile" ? "Un profil ne peut pas être fusionné avec lui-même." : err.code === "speaker_merge_source_already_merged" ? "Ce profil source a déjà été fusionné." : err.message;
      showToast(friendly, true);
    } finally {
      if (submit) submit.disabled = false;
    }
  });
}

async function quickRenameSpeaker(id, currentName) {
  const name = await promptText({ title: "Confirmer le profil", label: "Nom du profil", value: currentName || "", confirmLabel: "Confirmer" });
  if (name == null || !name.trim()) return;
  try { await api.renameSpeaker(id, name.trim()); showToast("Profil mis à jour."); void refreshRouteInPlace(); } catch (err) { showToast(err.message, true); }
}

async function renderSpeakerOperations() {
  if (!hasOperation("GET", "/api/v1/speaker-operations")) return `<div class="page-head"><div><a href="/speakers" data-link>← Interlocuteurs</a><h1>Historique des corrections</h1><p>Cette vue nécessite l’API Ambient 1.3.0 ou supérieure.</p></div></div>`;
  const data = await api.speakerOperations({ limit: 50, offset: 0 });
  const items = data.items || [];
  const page = data.page || {};
  const limit = Number(page.limit || 50);
  const offset = Number(page.offset || 0);
  const total = Number(page.total ?? items.length);
  const nextOffset = offset + items.length;
  const hasMore = total > nextOffset;
  return `<div class="page-head"><div><a href="/speakers" data-link>← Interlocuteurs</a><h1>Historique des corrections</h1><p>Fusions et extractions de profils speakers. Les opérations restent auditables et peuvent être annulées uniquement lorsque le backend l’autorise.</p></div></div>
    <section class="panel"><div class="panel__head"><h2><span id="speaker-operation-count">${esc(total)}</span> opération(s)</h2><span class="badge neutral">API 1.3+</span></div><div class="panel__body"><div class="operation-list" id="speaker-operation-list">${items.length ? items.map(speakerOperationRow).join("") : empty("Aucune opération speaker.")}</div><div class="secondary-pagination" id="speaker-operation-pagination" ${hasMore ? "" : "hidden"}><span class="muted">${esc(Math.min(nextOffset, total))} / ${esc(total)} chargée(s)</span><button class="btn small secondary" id="load-more-speaker-operations" type="button" data-limit="${esc(limit)}" data-offset="${esc(nextOffset)}">Charger la suite</button></div></div></section>`;
}

function speakerOperationRow(op) {
  const merge = op.operation_type === "merge";
  const summary = merge
    ? `Profil #${esc(op.source_profile_id ?? "—")} → profil #${esc(op.target_profile_id ?? "—")}`
    : `Profil #${esc(op.source_profile_id ?? "—")} → nouveau profil #${esc(op.created_profile_id ?? "—")}`;
  return `<article class="operation-row"><div><div class="actions"><strong>${merge ? "Fusion" : "Extraction"}</strong><span class="badge ${op.status === "undone" ? "neutral" : "success"}">${esc(op.status === "undone" ? "annulée" : "active")}</span></div><div>${summary}</div><div class="meta"><span>${esc(fmtDate(op.created_at, { timeStyle: "short" }))}</span><span class="code">${esc(op.id)}</span>${op.undone_at ? `<span>Annulée ${esc(fmtDate(op.undone_at, { timeStyle: "short" }))}</span>` : ""}</div></div><div class="actions">${op.undo_available && op.status !== "undone" ? `<button class="btn small secondary undo-speaker-operation" type="button" data-operation-id="${esc(op.id)}">Annuler l’opération</button>` : `<span class="muted">Annulation indisponible</span>`}</div></article>`;
}

function bindSpeakerOperationActions(root = document) {
  root.querySelectorAll(".undo-speaker-operation").forEach(button => {
    if (button.dataset.operationBound === "1") return;
    button.dataset.operationBound = "1";
    button.addEventListener("click", async () => {
      const operationId = button.dataset.operationId || "";
      if (!operationId || !await confirmAction({ title: "Annuler l’opération", message: "Annuler cette opération speaker ?", details: "Le backend refusera si les données ont évolué de façon incompatible.", confirmLabel: "Annuler l’opération" })) return;
      button.disabled = true;
      try {
        const result = await api.undoSpeakerOperation(operationId);
        showToast(result.already_undone ? "Cette opération était déjà annulée." : "Opération annulée.");
        void refreshRouteInPlace();
      } catch (err) {
        const friendly = err.code === "speaker_operation_conflict" ? "L’opération ne peut plus être annulée de façon sûre car les données ont évolué." : err.message;
        showToast(friendly, true);
        button.disabled = false;
      }
    });
  });
}

function bindSpeakerOperations() {
  bindSpeakerOperationActions(document);
  const button = document.querySelector("#load-more-speaker-operations");
  if (!button || button.dataset.paginationBound === "1") return;
  button.dataset.paginationBound = "1";
  button.addEventListener("click", async () => {
    const limit = Math.max(1, Math.min(200, Number(button.dataset.limit || 50)));
    const offset = Math.max(0, Number(button.dataset.offset || 0));
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      const data = await api.speakerOperations({ limit, offset });
      const items = data.items || [];
      const list = document.querySelector("#speaker-operation-list");
      if (list && items.length) {
        if (offset === 0) list.innerHTML = "";
        list.insertAdjacentHTML("beforeend", items.map(speakerOperationRow).join(""));
        bindSpeakerOperationActions(list);
      }
      const total = Number(data?.page?.total ?? offset + items.length);
      const nextOffset = offset + items.length;
      const count = document.querySelector("#speaker-operation-count");
      if (count) count.textContent = String(total);
      const pagination = document.querySelector("#speaker-operation-pagination");
      const summary = pagination?.querySelector(".muted");
      if (summary) summary.textContent = `${Math.min(nextOffset, total)} / ${total} chargée(s)`;
      button.dataset.offset = String(nextOffset);
      button.disabled = false;
      button.removeAttribute("aria-busy");
      if (!items.length || nextOffset >= total) {
        if (pagination) pagination.hidden = true;
      }
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  });
}


  return {
    renderSpeakers,
    bindSpeakers,
    renderSpeaker,
    bindSpeaker,
    renderSpeakerOperations,
    bindSpeakerOperations,
  };
}
