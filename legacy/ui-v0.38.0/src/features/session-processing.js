/**
 * Audio retenu, retraitement et comparaisons STT du workspace Session.
 *
 * Les dépendances applicatives sont injectées pour éviter tout import circulaire
 * avec app.js, qui reste coordinateur du routeur et du cycle SSE.
 */
export function createSessionProcessingFeature({
  api, state, hasOperation, esc, apiItems, CONTRACT_PATHS, sessionRoutingStatsSummary,
  fmtDate, fmtDuration, formatBytes, formatConfidence, beginUiInteraction, endUiInteraction,
  confirmAction, showToast, setSessionActionPending, navigate, refreshRouteInPlace,
  endActivePreview,
}) {

function sessionAudioPanel(audio, sessionId, reprocessJobs = [], comparisonJobs = [], routingStats = null) {
  if (!audio) return "";
  const archives = apiItems(audio, "archives");
  const availableArchives = archives.filter(item => item?.available);
  const retained = Boolean(audio.audio_retained);
  const kept = Boolean(audio.keep_audio);
  const mode = audio.mode || "—";
  const comparisonAvailable = availableArchives.length > 0 && hasOperation("GET", CONTRACT_PATHS.sttComparisonTargets) && hasOperation("POST", CONTRACT_PATHS.sessionSttComparisons);
  return `<section class="panel session-side-panel" id="session-audio-panel">
    <div class="panel__head compact-head"><div><h2>Audio de session</h2><span class="muted">Rétention ${esc(mode)}</span></div><span class="badge ${kept ? "success" : retained ? "neutral" : "warn"}">${kept ? "protégé" : retained ? "retenu" : "non retenu"}</span></div>
    <div class="panel__body session-side-compact">
      <div class="meta"><span>${esc(archives.length)} archive(s)</span><span>${esc(formatBytes(audio.total_bytes ?? archives.reduce((sum,item)=>sum+Number(item.size_bytes||0),0)))}</span><span>${esc(fmtDuration(audio.total_duration_ms ?? archives.reduce((sum,item)=>sum+Number(item.duration_ms||0),0)))}</span></div>
      <div class="actions audio-retention-actions">${retained && !kept ? `<button class="btn small secondary" id="retain-session-audio" type="button">Conserver</button>` : ""}${retained && kept ? `<button class="btn small danger" id="release-session-audio" type="button">Ne plus protéger</button>` : ""}</div>
      ${archives.length ? `<div class="session-audio-list">${archives.map(item => `<article class="session-audio-row"><div><strong>${esc(item.source_kind || "audio")}</strong><div class="meta"><span>${esc(item.source_node || "source locale")}</span>${item.source_key ? `<span class="code">${esc(item.source_key)}</span>` : ""}<span>${esc(fmtDuration(item.duration_ms || 0))}</span><span>${esc(formatBytes(item.size_bytes || 0))}</span><span>${esc(item.state || "—")}</span></div></div>${item.available ? `<button class="btn small secondary play-session-audio-archive" type="button" data-archive-id="${esc(item.id)}">Écouter</button>` : `<span class="badge neutral">indisponible</span>`}</article>`).join("")}</div>` : `<p class="muted">Aucune archive audio retenue pour cette session.</p>`}
      <p class="muted">La lecture passe par une preview protégée anti-réingestion. Libérer la protection ne supprime pas immédiatement le fichier : il redevient éligible à la politique de rétention.</p>
      ${sessionRoutingStatsSummary(routingStats)}
      ${hasOperation("POST", "/api/v1/sessions/{session_id}/audio/reprocess") ? `<div class="audio-reprocess-box"><strong>Retraiter depuis l’audio retenu</strong><p class="muted">Prévisualiser d’abord l’impact, puis lancer STT, diarisation ou traitement complet. Le mode <span class="code">replace</span> est signalé comme destructif par le plan backend.</p><div class="actions"><button class="btn small secondary session-audio-reprocess" type="button" data-processing="full">Prévisualiser un retraitement complet</button><button class="btn small ghost session-audio-reprocess-jobs" type="button">Jobs (${esc(reprocessJobs.length)})</button></div></div>` : ""}
      ${comparisonAvailable ? `<div class="audio-comparison-box"><strong>Comparer les modèles STT</strong><p class="muted">Comparaison asynchrone et non destructive sur le même extrait audio. Sans transcription humaine de référence, les scores mesurent l’accord entre modèles et ne désignent pas automatiquement un gagnant.</p><div class="actions"><button class="btn small secondary session-stt-compare" type="button">Comparer…</button><button class="btn small ghost session-stt-comparison-jobs" type="button">Historique (${esc(comparisonJobs.length)})</button></div></div>` : ""}
    </div>
  </section>`;
}

async function openAudioReprocessDialog(sessionId, processing = "full") {
  beginUiInteraction("audio-reprocess");
  try {
    const audioData = await api.sessionAudio(sessionId);
    const sourceKeys = [...new Set(apiItems(audioData, "archives").filter(item => item?.available && item?.source_key).map(item => String(item.source_key)))];
    const dialog = document.createElement("dialog");
    dialog.className = "audio-reprocess-dialog";
    dialog.innerHTML = `<form id="audio-reprocess-form"><div class="dialog__head"><div><h2>Retraiter l’audio conservé</h2><p class="muted">Le backend calcule d’abord un plan sans modifier la session.</p></div></div><div class="dialog__body">${sourceKeys.length ? `<div class="field"><span class="field-label">Sources audio</span><div class="source-key-selector">${sourceKeys.map(key => `<label><input type="checkbox" name="source_key" value="${esc(key)}" checked /> <span class="code">${esc(key)}</span></label>`).join("")}</div><p class="muted">CCR-025 : le retraitement peut cibler uniquement les archives provenant des sources cochées.</p></div>` : ""}<div class="grid two"><div class="field"><label for="audio-reprocess-processing">Traitement</label><select class="select" id="audio-reprocess-processing" name="processing"><option value="full" ${processing === "full" ? "selected" : ""}>STT + diarisation</option><option value="stt">STT uniquement</option><option value="diarization">Diarisation uniquement</option></select></div><div class="field"><label for="audio-reprocess-strategy">Stratégie</label><select class="select" id="audio-reprocess-strategy" name="strategy"><option value="revision" selected>Révision (recommandé)</option><option value="append">Ajouter</option><option value="replace">Remplacer</option></select></div></div><div class="grid two"><div class="field"><label for="audio-reprocess-start">Début ms <span class="muted">optionnel</span></label><input class="input" id="audio-reprocess-start" name="range_start_ms" type="number" min="0" /></div><div class="field"><label for="audio-reprocess-end">Fin ms <span class="muted">optionnel</span></label><input class="input" id="audio-reprocess-end" name="range_end_ms" type="number" min="0" /></div></div><div id="audio-reprocess-plan" class="audio-reprocess-plan"><p class="muted">Lance une prévisualisation pour connaître les segments affectés.</p></div></div><div class="dialog__foot"><button class="btn ghost cancel-audio-reprocess" type="button">Fermer</button><button class="btn secondary preview-audio-reprocess" type="button">Prévisualiser</button><button class="btn run-audio-reprocess" type="submit" disabled>Lancer</button></div></form>`;
    document.body.append(dialog);
    const form = dialog.querySelector("#audio-reprocess-form");
    const planNode = dialog.querySelector("#audio-reprocess-plan");
    const runButton = dialog.querySelector(".run-audio-reprocess");
    let lastPayload = null;
    let lastPlan = null;
    const payloadFromForm = dryRun => {
      const fd = new FormData(form);
      const start = fd.get("range_start_ms");
      const end = fd.get("range_end_ms");
      const selectedSourceKeys = fd.getAll("source_key").map(String).filter(Boolean);
      return { processing: fd.get("processing") || "full", strategy: fd.get("strategy") || "revision", source_keys: sourceKeys.length ? selectedSourceKeys : null, range_start_ms: start === "" ? null : Number(start), range_end_ms: end === "" ? null : Number(end), dry_run: dryRun };
    };
    const invalidatePlan = () => {
      lastPayload = null;
      lastPlan = null;
      runButton.disabled = true;
      planNode.innerHTML = `<p class="muted">Paramètres modifiés : relance une prévisualisation avant de lancer le retraitement.</p>`;
    };
    form?.addEventListener("input", invalidatePlan);
    form?.addEventListener("change", invalidatePlan);
    dialog.querySelector(".cancel-audio-reprocess")?.addEventListener("click", () => dialog.close());
    dialog.querySelector(".preview-audio-reprocess")?.addEventListener("click", async event => {
      const button = event.currentTarget; button.disabled = true; runButton.disabled = true;
      try {
        lastPayload = payloadFromForm(true);
        if (sourceKeys.length && !lastPayload.source_keys?.length) throw new Error("Sélectionne au moins une source audio.");
        const result = await api.reprocessSessionAudio(sessionId, lastPayload);
        lastPlan = result?.plan || result;
        const destructive = Boolean(lastPlan?.destructive);
        planNode.innerHTML = `<div class="alert ${destructive ? "warn" : ""}"><strong>${destructive ? "Plan destructif" : "Plan de retraitement"}</strong><div class="meta"><span>${esc(lastPlan?.affected_segment_count ?? lastPlan?.affected_segment_ids?.length ?? 0)} segment(s) affecté(s)</span><span>${esc(lastPlan?.processing || lastPayload.processing)}</span><span>${esc(lastPlan?.strategy || lastPayload.strategy)}</span>${lastPlan?.effective_range ? `<span>${esc(lastPlan.effective_range.start_ms)}–${esc(lastPlan.effective_range.end_ms)} ms</span>` : ""}</div>${destructive ? `<p>La stratégie sélectionnée peut superseder/remplacer des segments. Vérifie le plan avant de lancer.</p>` : ""}</div>`;
        runButton.disabled = false;
      } catch (err) { planNode.innerHTML = `<div class="alert error"><strong>Prévisualisation impossible</strong><span>${esc(err.message)}</span></div>`; }
      finally { button.disabled = false; }
    });
    form?.addEventListener("submit", async event => {
      event.preventDefault();
      if (!lastPlan || !lastPayload) return;
      const destructive = Boolean(lastPlan.destructive);
      if (destructive && !await confirmAction({ title: "Lancer un retraitement destructif", message: "Le plan indique que des segments existants seront remplacés/superseded.", confirmLabel: "Lancer le retraitement" })) return;
      runButton.disabled = true;
      try {
        const payload = { ...lastPayload, dry_run: false, idempotency_key: `ui-${sessionId}-${Date.now()}` };
        const result = await api.reprocessSessionAudio(sessionId, payload);
        showToast(`Retraitement lancé${result?.job_id ? ` · job ${result.job_id}` : ""}.`);
        dialog.close();
        state.pendingInvalidations.add("transcript.changed");
      } catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); runButton.disabled = false; }
    });
    dialog.addEventListener("close", () => { dialog.remove(); endUiInteraction("audio-reprocess", { flush: false }); }, { once: true });
    dialog.showModal();
  } catch (err) {
    endUiInteraction("audio-reprocess", { flush: false });
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  }
}

async function openAudioReprocessJobsDialog(sessionId) {
  beginUiInteraction("audio-reprocess-jobs");
  try {
    const data = await api.sessionAudioReprocessJobs(sessionId, 50);
    const jobs = apiItems(data, "jobs");
    const canCancelJobs = hasOperation("POST", CONTRACT_PATHS.cancelAudioReprocessJob);
    const dialog = document.createElement("dialog");
    dialog.className = "audio-reprocess-jobs-dialog";
    const jobMarkup = jobs.map(job => {
      const stateValue = String(job.state || "—");
      const cancellable = stateValue === "pending" || stateValue === "running" || stateValue === "cancelling";
      let action = "";
      if (cancellable && canCancelJobs && stateValue !== "cancelling") {
        action = `<button class="btn small danger cancel-audio-reprocess-job" type="button" data-job-id="${esc(job.id)}">Arrêter</button>`;
      } else if (cancellable && !canCancelJobs) {
        action = `<span class="badge warn">Contrat incomplet</span>`;
      } else if (stateValue === "cancelling") {
        action = `<span class="badge warn">Arrêt demandé…</span>`;
      }
      return `<article class="operation-row"><div><strong>${esc(job.id)}</strong><div class="meta"><span>${esc(stateValue)}</span><span>${esc(Math.round(Number(job.progress || 0) * (Number(job.progress || 0) <= 1 ? 100 : 1)))} %</span><span>${esc(fmtDate(job.updated_at, { timeStyle: "short" }))}</span></div>${job.last_error ? `<p class="error-text">${esc(job.last_error)}</p>` : ""}</div>${action ? `<div class="actions">${action}</div>` : ""}</article>`;
    }).join("");
    dialog.innerHTML = `<div class="dialog__head"><div><h2>Jobs de retraitement audio</h2><p class="muted">${canCancelJobs ? "Les jobs pending/running peuvent être arrêtés coopérativement sans tuer le daemon ni les moteurs partagés." : "Le contrat chargé n’expose pas l’opération d’annulation attendue par cette version."}</p></div></div><div class="dialog__body compact-list">${jobs.length ? jobMarkup : `<p class="muted">Aucun job de retraitement.</p>`}</div><div class="dialog__foot"><button class="btn close-audio-reprocess-jobs" type="button">Fermer</button></div>`;
    document.body.append(dialog);
    dialog.querySelector(".close-audio-reprocess-jobs")?.addEventListener("click", () => dialog.close());
    dialog.querySelectorAll(".cancel-audio-reprocess-job").forEach(button => button.addEventListener("click", async () => {
      const jobId = button.dataset.jobId || "";
      if (!jobId || !hasOperation("POST", CONTRACT_PATHS.cancelAudioReprocessJob)) return;
      button.disabled = true;
      button.textContent = "Arrêt demandé…";
      try {
        await api.cancelAudioReprocessJob(jobId);
        showToast("Demande d’arrêt envoyée au job de retraitement.");
        dialog.close();
        void openAudioReprocessJobsDialog(sessionId);
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        button.disabled = false;
        button.textContent = "Arrêter";
      }
    }));
    dialog.addEventListener("close", () => { dialog.remove(); endUiInteraction("audio-reprocess-jobs", { flush: false }); }, { once: true });
    dialog.showModal();
  } catch (err) { endUiInteraction("audio-reprocess-jobs", { flush: false }); showToast(err.message, true); }
}


function sttComparisonTargetLabel(target) {
  const model = target?.model || target?.provider || target?.backend || target?.id || "modèle";
  return `${model}${target?.language ? ` · ${target.language}` : ""}`;
}

function sttComparisonJobMarkup(job) {
  const stateValue = String(job?.state || "—");
  const progress = Math.max(0, Math.min(100, Math.round(Number(job?.progress || 0) * 100)));
  const result = job?.result && typeof job.result === "object" ? job.result : {};
  const results = Array.isArray(result.results) ? result.results : [];
  const pairwise = Array.isArray(result.pairwise) ? result.pairwise : [];
  const resultMarkup = results.length ? `<div class="stt-comparison-results">${results.map(item => {
    const metrics = [
      item.latency_median_ms == null ? (item.latency_ms == null ? "" : `${Math.round(Number(item.latency_ms))} ms`) : `médiane ${Math.round(Number(item.latency_median_ms))} ms`,
      item.rtf == null ? "" : `RTF ${Number(item.rtf).toFixed(2)}`,
      item.load_ms == null ? "" : `chargement ${Math.round(Number(item.load_ms))} ms`,
      item.repetitions == null ? "" : `${item.repetitions} run(s)`,
      item.wer == null ? "" : `WER ${formatConfidence(item.wer)}`,
      item.cer == null ? "" : `CER ${formatConfidence(item.cer)}`,
      item.word_count == null ? "" : `${item.word_count} mots`,
    ].filter(Boolean);
    return `<article class="stt-comparison-result"><div class="actions"><div><strong>${esc(sttComparisonTargetLabel(item))}</strong><div class="meta"><span>${esc(item.id || item.backend || "cible")}</span>${metrics.map(metric => `<span>${esc(metric)}</span>`).join("")}</div></div><span class="badge ${item.state === "completed" ? "success" : "warn"}">${esc(item.state || "—")}</span></div>${item.error ? `<p class="error-text">${esc(item.error)}</p>` : ""}${item.text ? `<pre>${esc(item.text)}</pre>` : `<p class="muted">Aucun texte retourné.</p>`}</article>`;
  }).join("")}</div>` : "";
  const pairwiseMarkup = pairwise.length ? `<details><summary>Accord entre modèles (${esc(pairwise.length)})</summary><table class="stt-pairwise"><thead><tr><th>Modèles</th><th>Accord mots</th><th>Distance</th></tr></thead><tbody>${pairwise.map(item => `<tr><td>${esc(item.left_id)} ↔ ${esc(item.right_id)}</td><td>${item.word_agreement == null ? "—" : esc(formatConfidence(item.word_agreement))}</td><td>${esc(item.word_edit_distance ?? "—")}</td></tr>`).join("")}</tbody></table><p class="muted">Sans référence humaine, cet accord mesure le désaccord relatif et non la vérité.</p></details>` : "";
  const speedRanking = Array.isArray(result?.ranking?.speed) && result.ranking.speed.length ? `<div class="benchmark-ranking"><strong>Vitesse</strong><span>${result.ranking.speed.map((id, index) => `${index + 1}. ${esc(id)}`).join(" · ")}</span></div>` : "";
  const qualityRanking = result.reference_provided && Array.isArray(result?.ranking?.quality_then_speed) && result.ranking.quality_then_speed.length ? `<div class="benchmark-ranking"><strong>Qualité puis vitesse</strong><span>${result.ranking.quality_then_speed.map((id, index) => `${index + 1}. ${esc(id)}`).join(" · ")}</span></div>` : "";
  return `<article class="operation-row stt-comparison-job"><div class="operation-row__main"><strong>${esc(job?.id || "job")}</strong><div class="meta"><span>${esc(stateValue)}</span><span>${esc(progress)} %</span><span>${esc(fmtDate(job?.updated_at, { timeStyle: "short" }))}</span>${result.reference_provided ? `<span>référence humaine</span>` : ""}</div>${job?.last_error ? `<p class="error-text">${esc(job.last_error)}</p>` : ""}${speedRanking}${qualityRanking}${resultMarkup}${pairwiseMarkup}</div></article>`;
}

async function openSttComparisonDialog(sessionId) {
  beginUiInteraction("stt-comparison-create");
  try {
    const [targetsData, audioData] = await Promise.all([api.sttComparisonTargets(), api.sessionAudio(sessionId)]);
    const targets = apiItems(targetsData, "targets");
    const archives = apiItems(audioData, "archives").filter(item => item?.available);
    if (!targets.length) {
      endUiInteraction("stt-comparison-create", { flush: false });
      return showToast("Aucun modèle STT n’est configuré pour la comparaison.", true);
    }
    if (!archives.length) {
      endUiInteraction("stt-comparison-create", { flush: false });
      return showToast("Aucune archive audio disponible pour comparer les modèles STT.", true);
    }
    const dialog = document.createElement("dialog");
    dialog.className = "stt-comparison-dialog";
    dialog.innerHTML = `<form id="stt-comparison-form"><div class="dialog__head"><div><h2>Comparer les modèles STT</h2><p class="muted">Le même extrait est transcrit séquentiellement par les modèles sélectionnés. La transcription de la session n’est jamais modifiée.</p></div></div><div class="dialog__body"><div class="field"><label for="stt-comparison-archive">Archive audio</label><select class="select" id="stt-comparison-archive" name="audio_archive_id">${archives.map(item => `<option value="${esc(item.id)}">#${esc(item.id)} · ${esc(item.source_kind || "audio")} · ${esc(item.source_node || "source locale")}${item.source_key ? ` · ${esc(item.source_key)}` : ""} · ${esc(fmtDuration(item.duration_ms || 0))}</option>`).join("")}</select></div><div class="grid two"><div class="field"><label for="stt-comparison-start">Début ms <span class="muted">optionnel</span></label><input class="input" id="stt-comparison-start" name="range_start_ms" type="number" min="0" /></div><div class="field"><label for="stt-comparison-end">Fin ms <span class="muted">optionnel</span></label><input class="input" id="stt-comparison-end" name="range_end_ms" type="number" min="0" /></div></div><div class="field"><span class="field-label">Modèles</span><div class="stt-comparison-targets">${targets.map(target => `<label class="stt-comparison-target"><input type="checkbox" name="target_id" value="${esc(target.id)}" checked /><span><strong>${esc(sttComparisonTargetLabel(target))}</strong><span class="meta"><span>${esc(target.backend)}</span><span>${esc(target.source)}</span>${target.active ? `<span class="badge success">actif</span>` : ""}</span></span></label>`).join("")}</div></div><div class="grid two benchmark-controls"><div class="field"><label for="stt-comparison-repetitions">Répétitions mesurées</label><select class="select" id="stt-comparison-repetitions" name="repetitions"><option value="1">1</option><option value="2" selected>2 (recommandé)</option><option value="3">3</option><option value="4">4</option><option value="5">5</option></select></div><div class="field"><label class="inline-check benchmark-warmup"><input id="stt-comparison-warmup" name="warmup" type="checkbox" checked /> Warmup non chronométré par cible</label><p class="muted">La médiane des runs est privilégiée pour comparer la vitesse.</p></div></div><div class="field"><label for="stt-comparison-reference">Transcription humaine de référence <span class="muted">optionnelle</span></label><textarea class="input" id="stt-comparison-reference" name="reference_text" rows="4" placeholder="Si fournie, le backend calcule notamment WER/CER."></textarea></div><div class="alert compact-alert"><strong>Non destructif.</strong> Sans référence humaine, l’accord entre modèles aide à comparer leurs sorties mais ne constitue pas une mesure automatique de vérité.</div></div><div class="dialog__foot"><button class="btn ghost close-stt-comparison" type="button">Fermer</button><button class="btn" type="submit">Lancer la comparaison</button></div></form>`;
    document.body.append(dialog);
    dialog.querySelector(".close-stt-comparison")?.addEventListener("click", () => dialog.close());
    dialog.querySelector("#stt-comparison-form")?.addEventListener("submit", async event => {
      event.preventDefault();
      const form = event.currentTarget;
      const fd = new FormData(form);
      const selectedTargets = fd.getAll("target_id").map(String).filter(Boolean);
      if (!selectedTargets.length) return showToast("Sélectionne au moins un modèle STT.", true);
      const startValue = fd.get("range_start_ms");
      const endValue = fd.get("range_end_ms");
      const start = startValue === "" ? null : Number(startValue);
      const end = endValue === "" ? null : Number(endValue);
      if (start != null && end != null && end <= start) return showToast("La fin de l’extrait doit être postérieure au début.", true);
      const submit = form.querySelector('button[type="submit"]');
      submit.disabled = true;
      try {
        const reference = String(fd.get("reference_text") || "").trim();
        const payload = {
          audio_archive_id: Number(fd.get("audio_archive_id")),
          range_start_ms: start,
          range_end_ms: end,
          target_ids: selectedTargets,
          reference_text: reference || null,
          repetitions: Math.max(1, Math.min(5, Number(fd.get("repetitions") || 1))),
          warmup: fd.get("warmup") === "on",
        };
        const job = await api.createSessionSttComparison(sessionId, payload);
        showToast(`Comparaison STT lancée${job?.id ? ` · job ${job.id}` : ""}.`);
        dialog.close();
        setTimeout(() => void openSttComparisonJobsDialog(sessionId), 0);
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        submit.disabled = false;
      }
    });
    dialog.addEventListener("close", () => { dialog.remove(); endUiInteraction("stt-comparison-create", { flush: false }); }, { once: true });
    dialog.showModal();
  } catch (err) {
    endUiInteraction("stt-comparison-create", { flush: false });
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  }
}

async function openSttComparisonJobsDialog(sessionId) {
  beginUiInteraction("stt-comparison-jobs");
  const dialog = document.createElement("dialog");
  dialog.className = "stt-comparison-jobs-dialog";
  dialog.innerHTML = `<div class="dialog__head"><div><h2>Comparaisons STT</h2><p class="muted">Historique non destructif des comparaisons effectuées sur l’audio retenu.</p></div><button class="btn small secondary refresh-stt-comparisons" type="button">Actualiser</button></div><div class="dialog__body compact-list" id="stt-comparison-jobs-body"><p class="muted">Chargement…</p></div><div class="dialog__foot"><button class="btn close-stt-comparison-jobs" type="button">Fermer</button></div>`;
  document.body.append(dialog);
  let refreshTimer = null;
  let closed = false;
  const body = dialog.querySelector("#stt-comparison-jobs-body");
  const refresh = async () => {
    clearTimeout(refreshTimer);
    if (closed) return;
    try {
      const data = await api.sessionSttComparisons(sessionId, 50);
      const jobs = apiItems(data, "jobs");
      body.innerHTML = jobs.length ? jobs.map(sttComparisonJobMarkup).join("") : `<p class="muted">Aucune comparaison STT pour cette session.</p>`;
      if (jobs.some(job => job?.state === "pending" || job?.state === "running")) refreshTimer = setTimeout(refresh, 2500);
    } catch (err) {
      body.innerHTML = `<div class="alert error"><strong>Impossible de charger les comparaisons</strong><span>${esc(err.message)}</span></div>`;
    }
  };
  dialog.querySelector(".refresh-stt-comparisons")?.addEventListener("click", () => void refresh());
  dialog.querySelector(".close-stt-comparison-jobs")?.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    closed = true;
    clearTimeout(refreshTimer);
    dialog.remove();
    endUiInteraction("stt-comparison-jobs", { flush: false });
  }, { once: true });
  dialog.showModal();
  await refresh();
}

async function continueClosedSession(sessionId, button = null) {
  if (!hasOperation("POST", CONTRACT_PATHS.continueSession)) return;
  if (button) setSessionActionPending(button, true, "Continuation de la session…");
  const run = async replaceActive => api.continueSession(sessionId, { replace_active: Boolean(replaceActive) });
  try {
    let result;
    try { result = await run(false); }
    catch (err) {
      if (err.code !== "active_session_conflict") throw err;
      const confirmed = await confirmAction({ title: "Remplacer la session active", message: "Une autre session live est active. La fermer proprement puis continuer cette session ?", details: "Le backend doit flush les buffers de la session active avant la transition.", confirmLabel: "Remplacer et continuer" });
      if (!confirmed) return;
      result = await run(true);
    }
    showToast("Session remise comme session courante.");
    state.pendingInvalidations.clear();
    navigate(`/sessions/${result?.id || sessionId}`);
  } catch (err) {
    const friendly = err.code === "session_audio_unavailable" ? "L’enregistrement historique n’est plus disponible : cette session ne peut pas être continuée." : err.message;
    showToast(`${friendly}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  } finally {
    if (button?.isConnected) setSessionActionPending(button, false, "Continuer cette session");
  }
}


async function playSessionAudioArchive(sessionId, archiveId, { seek = 0, end = Number.NaN, label = "Audio de session" } = {}) {
  if (!archiveId) throw new Error("Archive audio invalide.");
  await endActivePreview({ silent: true });
  const lease = await api.startSessionAudioPreview(sessionId, archiveId);
  if (!lease?.preview_id || !String(lease.audio_url || "").startsWith("/api/v1/audio-previews/")) {
    throw new Error("Réponse de preview audio invalide ou URL non locale.");
  }

  state.activePreviewId = lease.preview_id;
  const dock = document.querySelector("#session-audio-dock");
  const player = document.querySelector("#session-audio-dock-player");
  const labelNode = document.querySelector("#session-audio-dock-label");
  if (!player) {
    await endActivePreview({ silent: true });
    throw new Error("Lecteur audio de session indisponible.");
  }

  if (dock) dock.hidden = false;
  if (labelNode) labelNode.textContent = label;
  player.src = lease.audio_url;
  player.hidden = false;
  player.ontimeupdate = Number.isFinite(end)
    ? () => {
        if (player.currentTime >= end) {
          player.pause();
          void endActivePreview({ silent: true });
        }
      }
    : null;
  player.onended = () => void endActivePreview({ silent: true });
  player.onerror = () => void endActivePreview({ silent: true });

  const applySeek = () => {
    if (Number.isFinite(seek) && seek > 0) {
      try { player.currentTime = seek; } catch {}
    }
  };
  if (player.readyState >= 1) applySeek();
  else player.addEventListener("loadedmetadata", applySeek, { once: true });

  try {
    await player.play();
  } catch {
    showToast("Préécoute prête : utilise le bouton Lecture du lecteur audio.");
  }
  return lease;
}

function bindTranscriptAudioJumps(sessionId, root = document) {
  root.querySelectorAll?.(".utterance-audio-jump").forEach(button => {
    if (button.dataset.audioJumpBound === "1") return;
    button.dataset.audioJumpBound = "1";
    button.addEventListener("click", async () => {
      const seek = Math.max(0, Number(button.dataset.audioSeek || 0));
      const end = Number(button.dataset.audioEnd || Number.NaN);
      try {
        await playSessionAudioArchive(sessionId, Number(button.dataset.archiveId || 0), {
          seek,
          end,
          label: `Extrait · ${button.getAttribute("aria-label")?.replace("Écouter le passage à ", "") || "lecture"}`,
        });
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      }
    });
  });
}

function bindSessionProcessing(sessionId) {
  bindTranscriptAudioJumps(sessionId);

  document.querySelectorAll(".play-session-audio-archive").forEach(button => button.addEventListener("click", async () => {
    try { await playSessionAudioArchive(sessionId, Number(button.dataset.archiveId || 0)); }
    catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); }
  }));

  document.querySelectorAll(".session-audio-reprocess").forEach(button => button.addEventListener("click", () => void openAudioReprocessDialog(sessionId, button.dataset.processing || "full")));
  document.querySelectorAll(".session-audio-reprocess-jobs").forEach(button => button.addEventListener("click", () => void openAudioReprocessJobsDialog(sessionId)));
  document.querySelectorAll(".session-stt-compare").forEach(button => button.addEventListener("click", () => void openSttComparisonDialog(sessionId)));
  document.querySelectorAll(".session-stt-comparison-jobs").forEach(button => button.addEventListener("click", () => void openSttComparisonJobsDialog(sessionId)));
  document.querySelector("#continue-session")?.addEventListener("click", event => void continueClosedSession(sessionId, event.currentTarget));

  document.querySelector("#close-session-audio-dock")?.addEventListener("click", async () => {
    const dock = document.querySelector("#session-audio-dock");
    if (dock) dock.hidden = true;
    await endActivePreview({ silent: true });
  });

  document.querySelector("#retain-session-audio")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api.retainSessionAudio(sessionId);
      showToast("Audio de session protégé contre la purge automatique.");
      await refreshRouteInPlace({ preserveScroll: true });
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    }
  });

  document.querySelector("#release-session-audio")?.addEventListener("click", async event => {
    if (!await confirmAction({
      title: "Ne plus protéger l’audio",
      message: "Retirer la protection de rétention de cette session ?",
      details: "Le fichier n’est pas supprimé immédiatement : il redevient éligible à la politique rolling. Le transcript et les profils globaux sont conservés.",
      confirmLabel: "Ne plus protéger",
      destructive: true,
    })) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api.releaseSessionAudio(sessionId);
      showToast("Protection audio retirée. L’archive redevient éligible à la politique de rétention.");
      await refreshRouteInPlace({ preserveScroll: true });
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    }
  });
}

  return {
    sessionAudioPanel,
    continueClosedSession,
    bindSessionProcessing,
    bindTranscriptAudioJumps,
  };
}
