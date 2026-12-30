/**
 * Transcription batch offline — API 1.28 / CCR-030, CCR-031, CCR-035, CCR-041..044, CCR-054, CCR-055 et CCR-060.
 *
 * Le batch reste une version parallèle tant qu'une promotion explicite n'a pas
 * été confirmée. Le frontend ne fusionne ni ne réécrit les segmentations : il
 * demande au backend une comparaison, un dry-run de promotion puis la mutation.
 */
export function createSessionBatchFeature({
  api,
  state,
  esc,
  fmtDate,
  hasOperation,
  CONTRACT_PATHS,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  confirmAction,
  refreshRouteInPlace,
}) {
  function batchJobId(job) {
    return String(job?.id || job?.batch_id || job?.batch_transcription_id || "");
  }

  function batchJobState(job) {
    return String(job?.state || job?.status || "unknown").toLowerCase();
  }

  function batchStateMeta(job) {
    const jobState = batchJobState(job);
    if (jobState === "completed" || jobState === "done") return { tone: "success", label: "terminé" };
    if (jobState === "running" || jobState === "processing") return { tone: "success", label: "en cours" };
    if (jobState === "cancelling") return { tone: "warn", label: "arrêt demandé" };
    if (jobState === "pending" || jobState === "queued") return { tone: "neutral", label: "mis en file" };
    if (["waiting", "deferred", "paused", "blocked"].includes(jobState)) return { tone: "warn", label: "en attente" };
    if (["failed", "error"].includes(jobState)) return { tone: "warn", label: "en erreur" };
    if (jobState === "cancelled" || jobState === "canceled") return { tone: "neutral", label: "annulé" };
    return { tone: "neutral", label: jobState || "inconnu" };
  }

  function batchCleanupState(job) {
    return String(job?.cleanup_state || "").toLowerCase();
  }

  function batchCleanupMeta(job) {
    const cleanupState = batchCleanupState(job);
    if (!cleanupState) return null;
    if (cleanupState === "completed") return { tone: "success", label: "nettoyé" };
    if (cleanupState === "running") return { tone: "success", label: "nettoyage LLM en cours" };
    if (cleanupState === "pending") return { tone: "neutral", label: "nettoyage LLM en attente" };
    if (cleanupState === "failed") return { tone: "warn", label: "nettoyage LLM en échec" };
    if (cleanupState === "disabled") return { tone: "neutral", label: "nettoyage LLM désactivé" };
    return { tone: "neutral", label: cleanupState };
  }

  function batchLifecycleToken(job) {
    return [batchJobState(job), batchCleanupState(job), job?.cleanup_attempts, job?.cleanup_updated_at, job?.cleanup_next_attempt_at, job?.document_id, job?.raw_document_id, job?.cleanup_document_id].join("|");
  }

  function batchDisplayName(job) {
    const readable = String(job?.display_name || "").trim();
    if (readable) return readable;
    const backend = String(job?.backend || job?.engine || job?.stt_backend || "Batch").trim();
    const model = String(job?.model || job?.model_id || "").trim();
    return model && !backend.toLowerCase().includes(model.toLowerCase()) ? `${backend} ${model}` : backend;
  }

  function batchDownloadUrl(job) {
    const documentId = job?.document_id || job?.session_document_id;
    return job?.download_url || (documentId ? `/api/v1/session-documents/${encodeURIComponent(documentId)}/download` : "");
  }

  function finiteNumber(value) {
    const number = Number(value);
    return value !== null && value !== undefined && Number.isFinite(number) ? number : null;
  }

  function formatBatchSeconds(value) {
    const seconds = finiteNumber(value);
    if (seconds == null) return "—";
    if (seconds < 60) return `${Math.round(seconds)} s`;
    const rounded = Math.max(0, Math.round(seconds));
    const hours = Math.floor(rounded / 3600);
    const minutes = Math.floor((rounded % 3600) / 60);
    const rest = rounded % 60;
    return hours ? `${hours} h ${String(minutes).padStart(2, "0")} min` : `${minutes} min ${String(rest).padStart(2, "0")} s`;
  }

  function batchProgressMarkup(job) {
    const raw = finiteNumber(job?.progress);
    if (raw == null) return "";
    const progress = Math.max(0, Math.min(1, raw));
    const percent = Math.round(progress * 100);
    const processed = finiteNumber(job?.audio_processed_seconds);
    const total = finiteNumber(job?.audio_total_seconds);
    const remaining = finiteNumber(job?.audio_remaining_seconds);
    const eta = finiteNumber(job?.eta_seconds);
    const currentChunk = finiteNumber(job?.current_chunk);
    const chunkCount = finiteNumber(job?.chunk_count);
    const rtf = finiteNumber(job?.effective_rtf);
    const elapsed = finiteNumber(job?.processing_elapsed_seconds);
    const chunks = currentChunk != null || chunkCount != null ? `${currentChunk ?? "—"} / ${chunkCount ?? "—"} chunks` : "";
    return `<div class="batch-progress-block" aria-label="Progression batch ${esc(percent)} %">
      <div class="batch-progress-head"><strong>${esc(percent)} %</strong><span>${processed != null ? `${esc(formatBatchSeconds(processed))} traitées` : ""}${total != null ? ` / ${esc(formatBatchSeconds(total))}` : ""}</span></div>
      <progress class="batch-progress" max="1" value="${esc(progress)}" aria-label="Progression ${esc(percent)} %">${esc(percent)} %</progress>
      <div class="meta batch-progress-meta">${remaining != null ? `<span>${esc(formatBatchSeconds(remaining))} restantes</span>` : ""}${eta != null ? `<span>ETA ${esc(formatBatchSeconds(eta))}</span>` : ""}${chunks ? `<span>${esc(chunks)}</span>` : ""}${rtf != null ? `<span>RTF ${esc(rtf.toFixed(2))}</span>` : ""}${elapsed != null ? `<span>${esc(formatBatchSeconds(elapsed))} calcul</span>` : ""}</div>
    </div>`;
  }

  function batchProgressToken(job) {
    return [job?.progress, job?.audio_processed_seconds, job?.audio_remaining_seconds, job?.eta_seconds, job?.current_chunk, job?.chunk_count, job?.effective_rtf, job?.processing_elapsed_seconds].join("|");
  }

  function batchJobRow(job) {
    const id = batchJobId(job);
    const meta = batchStateMeta(job);
    const cleanupMeta = batchCleanupMeta(job);
    const cleanupState = batchCleanupState(job);
    const stateName = batchJobState(job);
    const updated = job?.completed_at || job?.cancelled_at || job?.updated_at || job?.created_at;
    const downloadUrl = stateName === "completed" ? batchDownloadUrl(job) : "";
    const canCancel = ["pending", "running", "cancelling"].includes(stateName) && id && hasOperation("POST", CONTRACT_PATHS.batchCancel);
    const canDelete = !canCancel && stateName === "pending" && id && hasOperation("DELETE", CONTRACT_PATHS.batchTranscription);
    const canCompare = stateName === "completed" && id && hasOperation("GET", CONTRACT_PATHS.batchComparison);
    const bypassed = Array.isArray(job?.bypassed_guards) ? job.bypassed_guards.filter(Boolean) : [];
    const recovered = job?.recovered_after_restart === true || job?.recovered_after_restart === 1;
    const details = [
      id ? `<span>id ${esc(id)}</span>` : "",
      job?.language ? `<span>langue ${esc(job.language)}</span>` : "",
      job?.segment_count != null ? `<span>${esc(job.segment_count)} segment(s)</span>` : "",
      job?.attempts != null ? `<span>${esc(job.attempts)} tentative(s) STT</span>` : "",
      job?.cleanup_attempts != null ? `<span>${esc(job.cleanup_attempts)} tentative(s) nettoyage</span>` : "",
      job?.cleanup_provider ? `<span>LLM ${esc(job.cleanup_provider)}${job?.cleanup_model ? ` · ${esc(job.cleanup_model)}` : ""}</span>` : "",
      job?.raw_document_id != null ? `<span>brut #${esc(job.raw_document_id)}</span>` : "",
      job?.cleanup_document_id != null ? `<span>nettoyé #${esc(job.cleanup_document_id)}</span>` : "",
      job?.cleanup_next_attempt_at ? `<span>retry ${esc(fmtDate(job.cleanup_next_attempt_at, { timeStyle: "short" }))}</span>` : "",
      recovered && job?.recovery_count != null ? `<span>${esc(job.recovery_count)} reprise(s)</span>` : "",
      recovered && job?.recovered_at ? `<span>repris ${esc(fmtDate(job.recovered_at, { timeStyle: "short" }))}</span>` : "",
      job?.cancel_requested_at ? `<span>arrêt demandé ${esc(fmtDate(job.cancel_requested_at, { timeStyle: "short" }))}</span>` : "",
      job?.cancelled_at ? `<span>annulé ${esc(fmtDate(job.cancelled_at, { timeStyle: "short" }))}</span>` : "",
    ].filter(Boolean).join("");
    return `<article class="batch-job-row" data-batch-id="${esc(id)}" data-cleanup-state="${esc(cleanupState || "none")}">
      <div class="batch-job-row__main">
        <strong>${esc(batchDisplayName(job))}</strong>
        <div class="meta"><span class="badge ${meta.tone}">STT ${esc(meta.label)}</span>${cleanupMeta ? `<span class="badge ${cleanupMeta.tone}">${esc(cleanupMeta.label)}</span>` : ""}${recovered ? `<span class="badge warn">Reprise après redémarrage</span>` : ""}${job?.run_now ? `<span class="badge warn">Exécution forcée</span>` : ""}${updated ? `<span>${esc(fmtDate(updated, { timeStyle: "short" }))}</span>` : ""}${job?.reused ? `<span>réutilisé</span>` : ""}</div>
        <div class="batch-progress-slot">${batchProgressMarkup(job)}</div>
        ${job?.last_error || job?.error ? `<p class="error-text">${esc(job.last_error || job.error)}</p>` : ""}
        ${job?.cleanup_last_error ? `<p class="muted">Nettoyage LLM : ${esc(job.cleanup_last_error)}${job?.cleanup_next_attempt_at ? ` · nouvelle tentative ${esc(fmtDate(job.cleanup_next_attempt_at, { timeStyle: "short" }))}` : ""}</p>` : ""}
        ${details || bypassed.length ? `<details class="tool-details batch-job-details"><summary>Détails techniques</summary>${details ? `<div class="meta">${details}</div>` : ""}${job?.run_now ? `<div class="muted">Run now${bypassed.length ? ` · garde-fous contournés : ${esc(bypassed.join(", "))}` : ""}</div>` : ""}${job?.config_hash ? `<div class="muted code-path">config ${esc(job.config_hash)}</div>` : ""}${job?.source_hash ? `<div class="muted code-path">source ${esc(job.source_hash)}</div>` : ""}${recovered && job?.logical_key ? `<div class="muted code-path">travail logique ${esc(job.logical_key)}</div>` : ""}</details>` : ""}
      </div>
      <div class="actions batch-job-actions">
        ${canCompare ? `<button class="btn small secondary compare-session-batch" type="button" data-batch-id="${esc(id)}">Comparer</button>` : ""}
        ${downloadUrl ? `<a class="btn small ghost" href="${esc(downloadUrl)}" download>Télécharger</a>` : ""}
        ${canCancel ? `<button class="btn small ghost cancel-session-batch" type="button" data-batch-id="${esc(id)}" data-batch-state="${esc(stateName)}">${stateName === "pending" ? "Annuler" : stateName === "cancelling" ? "Arrêt demandé" : "Arrêter"}</button>` : ""}
        ${canDelete ? `<button class="btn small ghost delete-pending-batch" type="button" data-batch-id="${esc(id)}">Retirer de la file</button>` : ""}
      </div>
    </article>`;
  }

  function comparisonChangeRow(change) {
    const kind = String(change?.type || "change");
    const label = kind === "replace" ? "Remplacement" : kind === "insert" ? "Ajout batch" : kind === "delete" ? "Retrait live" : kind;
    return `<article class="batch-diff-row"><div class="batch-diff-row__head"><span class="badge neutral">${esc(label)}</span><span class="muted">live ${esc((change?.live_range || []).join("–") || "—")} · batch ${esc((change?.batch_range || []).join("–") || "—")}</span></div><div class="batch-diff-columns"><div><strong>Live</strong><p>${esc(change?.live || "∅")}</p></div><div><strong>Batch</strong><p>${esc(change?.batch || "∅")}</p></div></div></article>`;
  }

  function comparisonMarkup(comparison) {
    const agreement = Number(comparison?.word_agreement);
    const agreementLabel = Number.isFinite(agreement) ? `${(agreement * 100).toFixed(1)} %` : "—";
    const changes = Array.isArray(comparison?.changes) ? comparison.changes : [];
    return `<div class="batch-comparison-summary">
      <div class="status-queue-metrics status-queue-metrics--three"><div><strong>${esc(agreementLabel)}</strong><span>accord mots</span></div><div><strong>${esc(comparison?.word_edit_distance ?? "—")}</strong><span>distance d’édition</span></div><div><strong>${esc(comparison?.change_count ?? changes.length)}</strong><span>changements</span></div></div>
      <div class="meta"><span>Live ${esc(comparison?.live_word_count ?? "—")} mots</span><span>Batch ${esc(comparison?.batch_word_count ?? "—")} mots</span>${comparison?.changes_truncated ? `<span class="badge warn">diff tronqué</span>` : ""}</div>
      <p class="muted">Comparaison textuelle normalisée : elle ne prétend pas aligner les segmentations temporelles live et batch une à une.</p>
      ${changes.length ? `<div class="batch-diff-list">${changes.map(comparisonChangeRow).join("")}</div>` : `<p class="muted">Aucun bloc de changement retourné.</p>`}
    </div>`;
  }

  function batchComparisonDialog() {
    return `<dialog id="batch-comparison-dialog" class="batch-comparison-dialog"><div class="dialog__head"><div><h2>Comparer live ↔ batch</h2><p class="muted" id="batch-comparison-name"></p></div></div><div class="dialog__body" id="batch-comparison-content">Chargement…</div><div class="dialog__foot"><button class="btn ghost" id="close-batch-comparison" type="button">Fermer</button><span class="dialog__spacer"></span><button class="btn" id="promote-batch" type="button" hidden>Promouvoir ce batch…</button></div></dialog>`;
  }

  function sessionBatchPanel(session, audio, jobs = [], page = null) {
    if (!hasOperation("GET", CONTRACT_PATHS.sessionBatchTranscriptions)) return "";
    const archives = Array.isArray(audio?.archives) ? audio.archives : Array.isArray(audio?.items) ? audio.items : [];
    const eligible = session?.status === "closed" && archives.some(item => item?.available);
    const hasCompleted = jobs.some(job => batchJobState(job) === "completed");
    const canEnqueue = eligible && hasOperation("POST", CONTRACT_PATHS.sessionBatchTranscriptions);
    const canRunNow = eligible && hasOperation("POST", CONTRACT_PATHS.batchRunNow);
    const enqueueLabel = hasCompleted ? "Retraiter" : "Mettre en file";
    const pageLimit = Number(page?.limit || 50);
    const pageOffset = Number(page?.offset || 0);
    const pageTotal = Number(page?.total ?? jobs.length);
    const hasMore = pageTotal > pageOffset + jobs.length;
    return `<section class="batch-session-panel" aria-labelledby="batch-session-title"><div class="document-section-title"><div><strong id="batch-session-title">Transcription batch offline</strong><p class="muted">Versions alternatives calculées après fermeture depuis l’audio retenu. Le STT et le nettoyage LLM sont deux étapes indépendantes ; un STT terminé reste utilisable pendant un nettoyage en attente.</p></div><span class="badge neutral" id="session-batch-count">${esc(pageTotal)}</span></div>
      <div class="actions">
        ${canEnqueue ? `<button class="btn small secondary enqueue-session-batch" type="button" data-force="${hasCompleted ? "true" : "false"}">${enqueueLabel}</button>` : `<span class="muted">${session?.status !== "closed" ? "Disponible après fermeture de la session." : "Aucune archive audio retenue disponible."}</span>`}
        ${canRunNow ? `<button class="btn small run-session-batch-now" type="button" data-force-new-version="${hasCompleted ? "true" : "false"}">${hasCompleted ? "Retraiter maintenant" : "Lancer maintenant"}</button>` : ""}
      </div>
      ${hasCompleted ? `<p class="muted">Une version batch terminée existe déjà. Aucun changement de modèle ne déclenche de retraitement automatique ; les actions ci-dessus créent explicitement une nouvelle version.</p>` : ""}
      ${jobs.length ? `<div class="compact-list batch-job-list" id="session-batch-job-list">${jobs.map(batchJobRow).join("")}</div>` : `<div class="compact-list batch-job-list" id="session-batch-job-list"><p class="muted batch-empty-state">Aucune retranscription batch pour cette session.</p></div>`}
      <div class="secondary-pagination" id="session-batch-pagination" ${hasMore ? "" : "hidden"}><span class="muted">${esc(Math.min(pageOffset + jobs.length, pageTotal))} / ${esc(pageTotal)} chargé(s)</span><button class="btn small secondary load-more-session-batch" type="button" data-limit="${esc(pageLimit)}" data-offset="${esc(pageOffset + jobs.length)}">Charger la suite</button></div>
      ${batchComparisonDialog()}</section>`;
  }

  function normalizeBatchJobs(data) {
    if (Array.isArray(data)) return data;
    if (Array.isArray(data?.items)) return data.items;
    if (Array.isArray(data?.jobs)) return data.jobs;
    if (Array.isArray(data?.batch_transcriptions)) return data.batch_transcriptions;
    return [];
  }

  function scheduleBatchPolling(sessionId, jobs) {
    clearTimeout(state.sessionBatchPollTimer);
    state.sessionBatchPollTimer = null;
    const tracked = new Map(jobs.map(job => [batchJobId(job), batchLifecycleToken(job)]).filter(([id, _token], index) => {
      const job = jobs[index];
      const sttState = batchJobState(job);
      const cleanupState = batchCleanupState(job);
      return id && (["pending", "running", "cancelling"].includes(sttState) || ["pending", "running"].includes(cleanupState) || (cleanupState === "failed" && Boolean(job?.cleanup_next_attempt_at)));
    }));
    const progressTokens = new Map(jobs.map(job => [batchJobId(job), batchProgressToken(job)]).filter(([id]) => id));
    if (!tracked.size) return;
    state.sessionBatchPollTimer = window.setTimeout(async () => {
      if (location.pathname !== `/sessions/${encodeURIComponent(sessionId)}`) return;
      if (document.querySelector("dialog[open]")) {
        scheduleBatchPolling(sessionId, jobs);
        return;
      }
      try {
        const current = normalizeBatchJobs(await api.sessionBatchTranscriptions(sessionId, { limit: 50, offset: 0, include_content: false }));
        const currentById = new Map(current.map(job => [batchJobId(job), batchLifecycleToken(job)]));
        const changed = [...tracked].some(([id, previous]) => currentById.get(id) !== previous);
        if (changed) {
          // Le refresh relit aussi GET /sessions/{id}; nécessaire pour CCR-033
          // car un batch terminé peut titrer une session encore « Sans titre ».
          await refreshRouteInPlace({ preserveScroll: true });
          return;
        }
        for (const job of current) {
          const id = batchJobId(job);
          if (!id || progressTokens.get(id) === batchProgressToken(job)) continue;
          const row = document.querySelector(`.batch-job-row[data-batch-id="${CSS.escape(id)}"]`);
          const slot = row?.querySelector(".batch-progress-slot");
          if (slot) slot.innerHTML = batchProgressMarkup(job);
        }
        scheduleBatchPolling(sessionId, current);
      } catch (err) {
        console.warn("[batch-poll]", err);
        scheduleBatchPolling(sessionId, jobs);
      }
    }, 4000);
  }

  async function deletePendingBatch(batchId, button) {
    const confirmed = await confirmAction({
      title: "Retirer ce batch de la file",
      message: "Supprimer ce job batch encore en attente ?",
      details: "Cette action historique ne supprime ni la session, ni le transcript live, ni les documents déjà générés.",
      confirmLabel: "Retirer de la file",
    });
    if (!confirmed) return;
    beginUiInteraction("session-batch-delete");
    button.disabled = true;
    try {
      await api.deletePendingBatchTranscription(batchId);
      showToast("Job batch retiré de la file.");
      await refreshRouteInPlace({ preserveScroll: true });
    } catch (err) {
      const message = err?.code === "batch_not_deletable"
        ? "Ce batch n’est plus en attente et ne peut plus être retiré de la file."
        : err.message;
      showToast(`${message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    } finally {
      endUiInteraction("session-batch-delete", { flush: false });
    }
  }

  async function cancelBatch(batchId, stateName, button) {
    const running = ["running", "cancelling"].includes(stateName);
    const confirmed = await confirmAction({
      title: running ? "Arrêter la retranscription batch" : "Annuler le batch",
      message: running ? "Demander l’arrêt coopératif de ce batch en cours ?" : "Annuler ce batch encore en attente ?",
      details: running
        ? "L’inférence STT en cours n’est pas interrompue au milieu d’une tranche. Le job peut rester temporairement en état « arrêt demandé ». Aucun résultat partiel ne sera présenté comme terminé."
        : "Le job passera directement à l’état annulé et ne démarrera pas.",
      confirmLabel: running ? "Demander l’arrêt" : "Annuler le batch",
      destructive: running,
    });
    if (!confirmed) return;
    beginUiInteraction("session-batch-cancel");
    button.disabled = true;
    try {
      const result = await api.cancelBatchTranscription(batchId);
      const nextState = batchJobState(result);
      showToast(nextState === "cancelling" ? "Arrêt demandé. Le statut sera rafraîchi jusqu’à l’arrêt effectif." : "Batch annulé.");
      await refreshRouteInPlace({ preserveScroll: true });
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    } finally {
      endUiInteraction("session-batch-cancel", { flush: false });
    }
  }

  function bindOnce(element, key, eventName, handler) {
    if (!element) return;
    const marker = `data-ambient-bound-${String(key).replace(/[^a-z0-9]+/gi, "-").toLowerCase()}`;
    if (element.hasAttribute(marker)) return;
    element.setAttribute(marker, "1");
    element.addEventListener(eventName, handler);
  }

  async function loadMoreSessionBatch(sessionId, button) {
    const limit = Math.max(1, Math.min(200, Number(button.dataset.limit || 50)));
    const offset = Math.max(0, Number(button.dataset.offset || 0));
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      const data = await api.sessionBatchTranscriptions(sessionId, { limit, offset, include_content: false });
      const items = normalizeBatchJobs(data);
      const list = document.querySelector("#session-batch-job-list");
      list?.querySelector(".batch-empty-state")?.remove();
      if (list && items.length) list.insertAdjacentHTML("beforeend", items.map(batchJobRow).join(""));
      const page = data?.page || {};
      const total = Number(page.total ?? offset + items.length);
      const nextOffset = offset + items.length;
      const count = document.querySelector("#session-batch-count");
      if (count) count.textContent = String(total);
      const pagination = document.querySelector("#session-batch-pagination");
      const summary = pagination?.querySelector(".muted");
      if (summary) summary.textContent = `${Math.min(nextOffset, total)} / ${total} chargé(s)`;
      button.dataset.offset = String(nextOffset);
      if (!items.length || nextOffset >= total) {
        if (pagination) pagination.hidden = true;
      } else {
        button.disabled = false;
        button.removeAttribute("aria-busy");
      }
      bindSessionBatch(sessionId, items);
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }

  function bindSessionBatch(sessionId, jobs = []) {
    scheduleBatchPolling(sessionId, jobs);

    document.querySelectorAll(".enqueue-session-batch").forEach(button => bindOnce(button, "batch-enqueue", "click", async () => {
      const force = button.dataset.force === "true";
      if (force) {
        const confirmed = await confirmAction({
          title: "Créer une nouvelle version batch",
          message: "Forcer une nouvelle retranscription même si le même audio et la même configuration ont déjà été traités ?",
          details: "Les versions historiques restent accessibles. Le transcript live n’est pas modifié.",
          confirmLabel: "Créer une nouvelle version",
        });
        if (!confirmed) return;
      }
      beginUiInteraction("session-batch-enqueue");
      button.disabled = true;
      try {
        const job = await api.enqueueSessionBatchTranscription(sessionId, { force });
        const id = batchJobId(job?.batch_transcription || job?.job || job);
        showToast(`Transcription batch mise en file${id ? ` · ${id}` : ""}. L’exécution peut attendre la fenêtre configurée et la disponibilité du live.`);
        await refreshRouteInPlace({ preserveScroll: true });
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        button.disabled = false;
      } finally {
        endUiInteraction("session-batch-enqueue", { flush: false });
      }
    }));

    document.querySelectorAll(".run-session-batch-now").forEach(button => bindOnce(button, "batch-run-now", "click", async () => {
      const forceNewVersion = button.dataset.forceNewVersion === "true";
      const confirmed = await confirmAction({
        title: forceNewVersion ? "Retraiter immédiatement" : "Lancer le batch maintenant",
        message: forceNewVersion ? "Créer une nouvelle version batch et la lancer immédiatement ?" : "Lancer immédiatement cette retranscription batch ?",
        details: "Cette exécution ponctuelle peut ignorer la fenêtre batch, une session live ouverte et une queue prioritaire occupée. Elle ne modifie ni guarded_windows, ni unrestricted_windows, ni la planification des autres jobs.",
        confirmLabel: forceNewVersion ? "Retraiter maintenant" : "Lancer maintenant",
      });
      if (!confirmed) return;
      beginUiInteraction("session-batch-run-now");
      button.disabled = true;
      try {
        const job = await api.runBatchNow(sessionId, forceNewVersion);
        const bypassed = Array.isArray(job?.bypassed_guards) ? job.bypassed_guards.filter(Boolean) : [];
        showToast(`Batch lancé en exécution forcée${bypassed.length ? ` · ${bypassed.join(", ")}` : ""}.`);
        await refreshRouteInPlace({ preserveScroll: true });
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        button.disabled = false;
      } finally {
        endUiInteraction("session-batch-run-now", { flush: false });
      }
    }));

    document.querySelectorAll(".cancel-session-batch").forEach(button => bindOnce(button, "batch-cancel", "click", () => {
      const batchId = String(button.dataset.batchId || "");
      const stateName = String(button.dataset.batchState || "");
      if (batchId) void cancelBatch(batchId, stateName, button);
    }));

    document.querySelectorAll(".delete-pending-batch").forEach(button => bindOnce(button, "batch-delete", "click", () => {
      const batchId = String(button.dataset.batchId || "");
      if (batchId) void deletePendingBatch(batchId, button);
    }));

    document.querySelectorAll(".load-more-session-batch").forEach(button => bindOnce(button, "batch-load-more", "click", () => void loadMoreSessionBatch(sessionId, button)));

    const dialog = document.querySelector("#batch-comparison-dialog");
    const content = document.querySelector("#batch-comparison-content");
    const name = document.querySelector("#batch-comparison-name");
    const promoteButton = document.querySelector("#promote-batch");
    bindOnce(document.querySelector("#close-batch-comparison"), "batch-comparison-close", "click", () => dialog?.close());
    bindOnce(dialog, "batch-comparison-dialog-close", "close", () => {
      endUiInteraction("session-batch-comparison", { flush: false });
      if (promoteButton) {
        promoteButton.hidden = true;
        delete promoteButton.dataset.batchId;
      }
    });

    document.querySelectorAll(".compare-session-batch").forEach(button => bindOnce(button, "batch-compare", "click", async () => {
      const batchId = String(button.dataset.batchId || "");
      if (!batchId) return;
      beginUiInteraction("session-batch-comparison");
      button.disabled = true;
      if (content) content.textContent = "Chargement…";
      if (name) name.textContent = button.closest(".batch-job-row")?.querySelector("strong")?.textContent || batchId;
      dialog?.showModal();
      try {
        const comparison = await api.compareBatchTranscription(batchId);
        if (content) content.innerHTML = comparisonMarkup(comparison);
        if (promoteButton) {
          promoteButton.hidden = !(comparison?.can_promote && hasOperation("POST", CONTRACT_PATHS.batchPromote));
          promoteButton.dataset.batchId = batchId;
        }
      } catch (err) {
        if (content) content.innerHTML = `<div class="alert error"><strong>Comparaison impossible</strong><span>${esc(err.message)}</span></div>`;
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      } finally {
        button.disabled = false;
      }
    }));

    bindOnce(promoteButton, "batch-promote", "click", async () => {
      const batchId = String(promoteButton.dataset.batchId || "");
      if (!batchId) return;
      promoteButton.disabled = true;
      try {
        const plan = await api.promoteBatchTranscription(batchId, { dry_run: true });
        if (plan?.dry_run !== true) throw new Error("Le backend n’a pas confirmé le dry-run de promotion.");
        dialog?.close();
        const confirmed = await confirmAction({
          title: "Promouvoir le batch en transcript principal",
          message: `Créer la révision ${plan?.revision ?? "suivante"} du transcript principal à partir de ce batch ?`,
          details: `${plan?.superseded_segment_count ?? "—"} segment(s) live seront supersédés et ${plan?.new_segment_count ?? "—"} nouveau(x) segment(s) seront créés. L’historique reste conservé.`,
          confirmLabel: "Promouvoir",
        });
        if (!confirmed) return;
        beginUiInteraction("session-batch-promote");
        const result = await api.promoteBatchTranscription(batchId, { dry_run: false });
        showToast(`Batch promu en révision ${result?.revision ?? "nouvelle"}. Transcript et session actualisés.`);
        await refreshRouteInPlace({ preserveScroll: false });
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      } finally {
        promoteButton.disabled = false;
        endUiInteraction("session-batch-promote", { flush: false });
      }
    });
  }

  return {
    sessionBatchPanel,
    bindSessionBatch,
    batchJobRow,
    batchStateMeta,
    batchDisplayName,
    batchProgressMarkup,
  };
}
