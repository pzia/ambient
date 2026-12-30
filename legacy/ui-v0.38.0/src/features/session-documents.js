/**
 * Documents Markdown et pièces jointes du workspace Session.
 *
 * Ce module contient les présentateurs et primitives de lecture/téléchargement.
 * Les mutations DOM restent bindées par le coordinateur Session afin de garder
 * une frontière progressive et faible risque.
 */
export function createSessionDocumentsFeature({
  api, state, esc, showToast, fmtDate, formatBytes, documentActions, iconAction, icon,
  beginUiInteraction, endUiInteraction, confirmAction, refreshRouteInPlace,
}) {

function attachmentsPanel(attachments, page = null) {
  const active = attachments.filter(item => item?.enabled_for_llm === true || item?.enabled_for_llm === 1).length;
  const limit = Number(page?.limit || 50);
  const offset = Number(page?.offset || 0);
  const total = Number(page?.total ?? attachments.length);
  const hasMore = total > offset + attachments.length;
  return `<section class="panel session-tool-panel">
    <div class="panel__head"><div><h2>Contexte & pièces jointes</h2><span class="muted">Documents locaux utilisables comme contexte auxiliaire par l’IA</span></div><div class="actions"><span class="badge neutral" id="session-attachment-count">${esc(total)} PJ</span><span class="badge ${active ? "success" : "neutral"}">${esc(active)} active(s) IA chargée(s)</span></div></div>
    <div class="panel__body">
      <details class="tool-details attachment-add"><summary class="btn small">+ Ajouter une pièce jointe</summary>
        <form id="attachment-upload-form" class="tool-form">
          <div class="field"><label for="attachment-file">Fichier local</label><input class="input" id="attachment-file" name="file" type="file" required /><small class="muted">Les fichiers <code>.eml</code> sont envoyés comme <code>message/rfc822</code> et extraits localement par API 1.13 (en-têtes + corps, <code>text/plain</code> préféré).</small></div>
          <div class="grid two compact-grid"><div class="field"><label for="attachment-kind">Type de contexte</label><select class="select" id="attachment-kind" name="kind"><option value="source_document">Document source</option><option value="user_note">Note utilisateur</option><option value="agenda">Agenda</option><option value="participants">Participants</option></select></div><label class="inline-check llm-toggle"><input type="checkbox" name="enabled_for_llm" checked /> Utiliser comme contexte IA</label></div>
          <div class="actions"><button class="btn small" type="submit">Attacher</button><span class="muted">Upload local JSON/base64 vers Ambient · extraction .eml locale garantie par le contrat.</span></div>
        </form>
      </details>
      <div class="compact-list" id="attachment-list">${attachments.length ? attachments.map(attachmentRow).join("") : `<p class="muted attachment-empty-state">Aucune pièce jointe.</p>`}</div>
      <div class="secondary-pagination" id="attachment-pagination" ${hasMore ? "" : "hidden"}><span class="muted">${esc(Math.min(offset + attachments.length, total))} / ${esc(total)} chargée(s)</span><button class="btn small secondary load-more-attachments" type="button" data-limit="${esc(limit)}" data-offset="${esc(offset + attachments.length)}">Charger la suite</button></div>
    </div>
  </section>`;
}

function attachmentRow(attachment) {
  const enabled = attachment.enabled_for_llm === true || attachment.enabled_for_llm === 1;
  const extraction = attachment.extraction_status || "inconnu";
  const extractionLabel = extraction === "ready" ? "Texte prêt" : extraction === "unsupported" ? "Non extractible" : extraction === "error" ? "Extraction en erreur" : extraction === "empty" ? "Texte vide" : extraction;
  const extractionTone = extraction === "ready" ? "success" : extraction === "error" ? "warn" : "neutral";
  const isEmail = String(attachment.filename || "").toLowerCase().endsWith(".eml") || attachment.mime_type === "message/rfc822";
  return `<article class="attachment-row"><div class="attachment-row__main"><strong>${isEmail ? `${icon("email")} ` : ""}${esc(attachment.filename || `PJ #${attachment.id}`)}</strong><div class="meta"><span>${esc(attachment.kind || "document")}</span><span>${esc(formatBytes(attachment.size_bytes))}</span></div><div class="attachment-badges"><span class="badge ${extractionTone}">${esc(extractionLabel)}</span><span class="badge ${enabled ? "success" : "neutral"}">${enabled ? "Utilisée par l’IA" : "Hors contexte IA"}</span></div>${attachment.extraction_error ? `<div class="muted">${esc(attachment.extraction_error)}</div>` : ""}</div><div class="actions"><button class="btn small ${enabled ? "secondary" : "ghost"} toggle-attachment" type="button" data-attachment-id="${esc(attachment.id)}" data-enabled="${enabled}">${enabled ? "Désactiver pour l’IA" : "Activer pour l’IA"}</button><button class="icon-btn delete-attachment" type="button" data-attachment-id="${esc(attachment.id)}" title="Supprimer la pièce jointe" aria-label="Supprimer la pièce jointe">×</button></div></article>`;
}

function documentJobStateMeta(job) {
  const value = String(job?.state || "pending").toLowerCase();
  if (value === "running") return { value, label: "Génération", tone: "success", active: true };
  if (value === "retry_wait") return { value, label: "Nouvel essai", tone: "warn", active: true };
  if (value === "completed") return { value, label: "Terminé", tone: "success", active: false };
  if (value === "failed") return { value, label: "Échec", tone: "error", active: false };
  if (value === "cancelled") return { value, label: "Annulé", tone: "neutral", active: false };
  return { value: "pending", label: "En attente", tone: "neutral", active: true };
}

function documentJobToken(job) {
  return [
    job?.id || "",
    job?.state || "",
    job?.attempts ?? "",
    job?.updated_at || "",
    job?.document_id ?? "",
    job?.next_attempt_at || "",
    job?.last_error || "",
  ].join("|");
}

function documentJobLabel(mode) {
  return mode === "summary" ? "Résumé" : "Conversation mise au propre";
}

function documentJobRow(job) {
  const stateMeta = documentJobStateMeta(job);
  const id = String(job?.id || "");
  const attempt = Number(job?.attempts || 0);
  const automatic = Boolean(job?.batch_transcription_id);
  const secondary = [];
  if (automatic) secondary.push("post-batch");
  if (job?.deduplicated) secondary.push("dédupliqué");
  if (job?.reused) secondary.push("réutilisé");
  if (attempt > 0) secondary.push(`${attempt} tentative${attempt > 1 ? "s" : ""}`);
  const timing = job?.next_attempt_at && stateMeta.value === "retry_wait"
    ? `Prochain essai ${fmtDate(job.next_attempt_at, { timeStyle: "short" })}`
    : job?.updated_at ? fmtDate(job.updated_at, { timeStyle: "short" }) : "";
  const details = job?.last_error ? `<p class="muted document-job-error">${esc(job.last_error)}</p>` : "";
  return `<article class="document-row document-job-row" data-document-job-id="${esc(id)}" data-document-job-token="${esc(documentJobToken(job))}" data-document-job-active="${stateMeta.active ? "true" : "false"}"><div><strong>${esc(documentJobLabel(job?.mode))}</strong><div class="meta"><span class="badge ${stateMeta.tone}">${esc(stateMeta.label)}</span>${secondary.map(item => `<span>${esc(item)}</span>`).join("")}${timing ? `<span>${esc(timing)}</span>` : ""}</div>${details}</div>${job?.document_id ? documentActions(job.document_id) : ""}</article>`;
}

function recentDocumentJobs(jobs = []) {
  return [...jobs]
    .sort((a, b) => new Date(b?.updated_at || b?.created_at || 0) - new Date(a?.updated_at || a?.created_at || 0))
    .slice(0, 8);
}

function documentsPanel(documents, batchJobs = [], page = null, documentJobs = []) {
  const batchById = new Map(batchJobs.map(job => [String(job?.id || job?.batch_id || ""), job]));
  const llmDocuments = documents.filter(document => document?.mode !== "batch_transcript");
  const batchDocuments = documents.filter(document => document?.mode === "batch_transcript");
  const visibleDocumentJobs = recentDocumentJobs(documentJobs);
  const limit = Number(page?.limit || 50);
  const offset = Number(page?.offset || 0);
  const total = Number(page?.total ?? documents.length);
  const hasMore = total > offset + documents.length;
  return `<section class="panel session-tool-panel">
    <div class="panel__head"><div><h2>Documents</h2><span class="muted">Productions LLM et transcriptions batch restent distinctes du transcript live</span></div><div class="actions"><button class="btn small secondary export-transcript-markdown" type="button" title="Exporter le transcript brut en Markdown">${icon("download")}<span>Exporter le transcript (.md)</span></button><span class="badge neutral" id="session-document-count">${esc(total)}</span></div></div>
    <div class="panel__body">
      <div class="document-quick-actions" role="group" aria-label="Génération rapide"><button class="btn quick-generate-document" type="button" data-mode="summary">Générer un résumé</button><button class="btn secondary quick-generate-document" type="button" data-mode="conversation">Mettre la conversation au propre</button></div>
      <p class="muted">Les demandes LLM créent maintenant un job persistant : l’interface peut être fermée pendant l’exécution et affiche les retries du backend. Après un batch, conversation et résumé peuvent aussi être planifiés automatiquement. Un document <span class="code">batch_transcript</span> est produit uniquement par le worker batch.</p>
      <details class="tool-details"><summary>Options avancées de génération LLM</summary><form id="document-generate-form" class="tool-form">
        <div class="grid two compact-grid"><div class="field"><label for="document-mode">Mode</label><select class="select" id="document-mode" name="mode"><option value="conversation">Conversation</option><option value="summary">Résumé</option></select></div><label class="inline-check llm-toggle"><input type="checkbox" name="force" /> Forcer une nouvelle génération</label></div>
        <div class="field"><label for="document-prompt">Instruction ponctuelle <span class="muted">(optionnelle)</span></label><textarea class="input api-json-input" id="document-prompt" name="prompt" rows="3" placeholder="Laisser vide pour utiliser le prompt par défaut configuré côté backend"></textarea></div>
        <div class="actions"><button class="btn small" type="submit">Générer avec ces options</button></div>
      </form></details>
      <div class="document-section-title"><strong>File documentaire</strong><span class="badge neutral" id="document-generation-job-count">${esc(documentJobs.length)}</span></div>
      <div class="compact-list document-list document-job-list" id="document-generation-job-list">${visibleDocumentJobs.length ? visibleDocumentJobs.map(documentJobRow).join("") : `<p class="muted document-job-empty-state">Aucun job documentaire récent.</p>`}</div>
      <div class="document-section-title" id="batch-document-section-title" ${batchDocuments.length ? "" : "hidden"}><strong>Transcriptions batch publiées</strong><span class="badge neutral" id="batch-document-loaded-count">${esc(batchDocuments.length)}</span></div>
      <div class="compact-list document-list" id="batch-document-list" ${batchDocuments.length ? "" : "hidden"}>${batchDocuments.map(document => documentRow(document, batchById)).join("")}</div>
      <div class="document-section-title"><strong>Documents LLM</strong><span class="badge neutral" id="llm-document-loaded-count">${esc(llmDocuments.length)}</span></div>
      <div class="compact-list document-list" id="llm-document-list">${llmDocuments.length ? llmDocuments.map(document => documentRow(document, batchById)).join("") : `<p class="muted document-empty-state">Aucun document LLM généré.</p>`}</div>
      <div class="secondary-pagination" id="document-pagination" ${hasMore ? "" : "hidden"}><span class="muted">${esc(Math.min(offset + documents.length, total))} / ${esc(total)} chargé(s)</span><button class="btn small secondary load-more-documents" type="button" data-limit="${esc(limit)}" data-offset="${esc(offset + documents.length)}">Charger la suite</button></div>
    </div>
  </section>`;
}

function documentVariantMeta(document, batch = {}) {
  let variant = String(document?.variant || "").toLowerCase();
  const documentId = Number(document?.id || 0);
  if (!variant && document?.mode === "batch_transcript") {
    if (documentId && Number(batch?.cleanup_document_id || 0) === documentId) variant = "cleaned";
    else if (documentId && Number(batch?.raw_document_id || 0) === documentId) variant = "raw";
  }
  if (variant === "cleaned") return { value: variant, label: "Nettoyé", tone: "success" };
  if (variant === "raw") return { value: variant, label: "Brut", tone: "neutral" };
  if (variant === "generated") return { value: variant, label: "Généré", tone: "neutral" };
  return { value: variant || "legacy", label: "Batch", tone: "neutral" };
}

function documentRow(document, batchById = new Map()) {
  if (document?.mode === "batch_transcript") {
    const batchId = String(document.batch_transcription_id || "");
    const batch = batchById.get(batchId) || {};
    const engine = batch.backend || batch.engine || batch.stt_backend || document.backend || "moteur batch";
    const model = batch.model || batch.model_id || document.model || "modèle non précisé";
    const status = batch.state || batch.status || "completed";
    const variant = documentVariantMeta(document, batch);
    const filename = document.filename || `batch-${batchId || document.id || "transcript"}-${variant.value}.md`;
    const downloadUrl = document.download_url || (document.id ? `/api/v1/session-documents/${encodeURIComponent(document.id)}/download` : "");
    const description = variant.value === "cleaned"
      ? "Version nettoyée par LLM ; le transcript batch brut reste conservé séparément."
      : variant.value === "raw"
        ? "Version brute persistée avant nettoyage LLM ; elle reste disponible même après publication d’une version nettoyée."
        : "Version offline indépendante : elle ne remplace pas le transcript live.";
    return `<article class="document-row document-row--batch" data-document-variant="${esc(variant.value)}"><div><strong>${esc(filename)}</strong><div class="meta"><span class="badge success">batch_transcript</span><span class="badge ${variant.tone}">${esc(variant.label)}</span><span>${esc(fmtDate(document.created_at || batch.completed_at || batch.updated_at, { timeStyle: "short" }))}</span><span>${esc(engine)}</span><span>${esc(model)}</span><span>STT ${esc(status)}</span></div><p class="muted">${esc(description)}</p></div><div class="document-dialog-actions">${document.id ? documentActions(document.id) : ""}${downloadUrl ? `<a class="icon-btn" href="${esc(downloadUrl)}" download="${esc(filename)}" title="Télécharger le Markdown batch ${esc(variant.label.toLowerCase())}" aria-label="Télécharger le Markdown batch ${esc(variant.label.toLowerCase())}">↓</a>` : ""}</div></article>`;
  }
  const label = document.mode === "summary" ? "Résumé" : "Conversation mise au propre";
  return `<article class="document-row"><div><strong>${label}</strong><div class="meta"><span>${esc(fmtDate(document.created_at, { timeStyle: "short" }))}</span><span>${esc(document.model || "modèle inconnu")}</span><span>${esc((document.attachment_ids || []).length)} PJ</span>${document.reused ? `<span>réutilisé</span>` : ""}</div></div>${documentActions(document.id)}</article>`;
}

function sessionDocumentDialog() {
  return `<dialog id="session-document-dialog" class="document-reader-dialog"><div class="dialog__head"><h2 id="session-document-title">Document Markdown</h2></div><div class="dialog__body"><div class="meta" id="session-document-meta"></div><pre class="markdown-view" id="session-document-content">Chargement…</pre></div><div class="dialog__foot"><div class="document-dialog-actions">${iconAction({ id: "copy-open-session-document", label: "Copier le Markdown", iconName: "copy", disabled: true })}${iconAction({ id: "download-open-session-document", label: "Télécharger le Markdown", iconName: "download", disabled: true })}</div><span class="dialog__spacer"></span><button class="btn" id="close-session-document" type="button">Fermer</button></div></dialog>`;
}

const sessionDocumentCache = new Map();

async function loadSessionDocument(documentId) {
  const id = Number(documentId || 0);
  if (!id) throw new Error("Document invalide.");
  if (!sessionDocumentCache.has(id)) sessionDocumentCache.set(id, api.sessionDocument(id).catch(err => { sessionDocumentCache.delete(id); throw err; }));
  return sessionDocumentCache.get(id);
}

function markdownFilename(doc) {
  const date = String(doc?.created_at || new Date().toISOString()).slice(0, 10);
  const variant = String(doc?.variant || "").toLowerCase();
  const mode = doc?.mode === "batch_transcript"
    ? `batch-transcript${variant === "raw" || variant === "cleaned" ? `-${variant}` : ""}`
    : doc?.mode === "summary" ? "resume" : "conversation";
  return `${date}-ambient-${mode}-${doc?.id || "document"}.md`;
}

async function copyMarkdown(doc) {
  const markdown = String(doc?.markdown || "");
  if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(markdown);
  else {
    const textarea = document.createElement("textarea");
    textarea.value = markdown;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.append(textarea);
    textarea.select();
    document.execCommand("copy");
    textarea.remove();
  }
  showToast("Markdown copié dans le presse-papiers.");
}

function downloadMarkdown(doc) {
  const blob = new Blob([String(doc?.markdown || "")], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = markdownFilename(doc);
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
  showToast("Document Markdown téléchargé.");
}


async function fileToBase64(file) {
  const buffer = await file.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  return btoa(binary);
}

function bindOnce(element, key, eventName, handler) {
  if (!element) return;
  const marker = `data-ambient-bound-${String(key).replace(/[^a-z0-9]+/gi, "-").toLowerCase()}`;
  if (element.hasAttribute(marker)) return;
  element.setAttribute(marker, "1");
  element.addEventListener(eventName, handler);
}

function pageTotal(data, fallback) {
  const total = Number(data?.page?.total);
  return Number.isFinite(total) ? total : fallback;
}

function updateSecondaryPagination(containerId, button, nextOffset, total) {
  const pagination = document.querySelector(containerId);
  const summary = pagination?.querySelector(".muted");
  if (summary) summary.textContent = `${Math.min(nextOffset, total)} / ${total} chargé(s)`;
  button.dataset.offset = String(nextOffset);
  button.disabled = false;
  button.removeAttribute("aria-busy");
  if (nextOffset >= total) {
    if (pagination) pagination.hidden = true;
  }
}

function renderedDocumentJobTokens() {
  return [...document.querySelectorAll("#document-generation-job-list .document-job-row")]
    .map(row => `${row.dataset.documentJobId || ""}:${row.dataset.documentJobToken || ""}`)
    .join("\n");
}

function documentJobsToken(jobs = []) {
  return recentDocumentJobs(jobs).map(job => `${job?.id || ""}:${documentJobToken(job)}`).join("\n");
}

function upsertDocumentJob(job) {
  if (!job?.id) return;
  const list = document.querySelector("#document-generation-job-list");
  if (!list) return;
  list.querySelector(".document-job-empty-state")?.remove();
  const existing = list.querySelector(`.document-job-row[data-document-job-id="${CSS.escape(String(job.id))}"]`);
  const wrapper = document.createElement("div");
  wrapper.innerHTML = documentJobRow(job);
  const next = wrapper.firstElementChild;
  if (!next) return;
  if (existing) existing.replaceWith(next);
  else list.prepend(next);
  while (list.querySelectorAll(".document-job-row").length > 8) list.lastElementChild?.remove();
  const count = document.querySelector("#document-generation-job-count");
  if (count) count.textContent = String(Math.max(Number(count.textContent || 0), list.querySelectorAll(".document-job-row").length));
}

function scheduleDocumentJobPolling(sessionId) {
  clearTimeout(state.sessionDocumentPollTimer);
  state.sessionDocumentPollTimer = null;
  const panel = document.querySelector('[data-session-tab-panel="documents"]');
  if (!panel) return;
  const previousToken = renderedDocumentJobTokens();
  state.sessionDocumentPollTimer = window.setTimeout(async () => {
    if (location.pathname !== `/sessions/${encodeURIComponent(sessionId)}`) return;
    const currentPanel = document.querySelector('[data-session-tab-panel="documents"]');
    if (!currentPanel) return;
    if (document.querySelector("dialog[open]")) {
      scheduleDocumentJobPolling(sessionId);
      return;
    }
    try {
      const data = await api.sessionDocumentJobs(sessionId, { limit: 50, offset: 0 });
      const jobs = Array.isArray(data?.items) ? data.items : Array.isArray(data?.jobs) ? data.jobs : [];
      const currentToken = documentJobsToken(jobs);
      if (currentToken !== previousToken) {
        await refreshRouteInPlace({ preserveScroll: true });
        return;
      }
      scheduleDocumentJobPolling(sessionId);
    } catch (err) {
      console.warn("[document-job-poll]", err);
      scheduleDocumentJobPolling(sessionId);
    }
  }, 1800);
}

async function loadMoreAttachments(sessionId, button) {
  const limit = Math.max(1, Math.min(200, Number(button.dataset.limit || 50)));
  const offset = Math.max(0, Number(button.dataset.offset || 0));
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    const data = await api.attachments(sessionId, { limit, offset });
    const items = Array.isArray(data?.items) ? data.items : Array.isArray(data?.attachments) ? data.attachments : [];
    const list = document.querySelector("#attachment-list");
    list?.querySelector(".attachment-empty-state")?.remove();
    if (list && items.length) list.insertAdjacentHTML("beforeend", items.map(attachmentRow).join(""));
    const total = pageTotal(data, offset + items.length);
    const nextOffset = offset + items.length;
    const count = document.querySelector("#session-attachment-count");
    if (count) count.textContent = `${total} PJ`;
    updateSecondaryPagination("#attachment-pagination", button, nextOffset, total);
    if (!items.length) document.querySelector("#attachment-pagination")?.setAttribute("hidden", "");
    bindSessionDocuments(sessionId);
  } catch (err) {
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

async function loadMoreDocuments(sessionId, button) {
  const limit = Math.max(1, Math.min(200, Number(button.dataset.limit || 50)));
  const offset = Math.max(0, Number(button.dataset.offset || 0));
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    const data = await api.sessionDocuments(sessionId, { limit, offset });
    const items = Array.isArray(data?.items) ? data.items : Array.isArray(data?.documents) ? data.documents : [];
    const batchItems = items.filter(item => item?.mode === "batch_transcript");
    const llmItems = items.filter(item => item?.mode !== "batch_transcript");
    const batchList = document.querySelector("#batch-document-list");
    const llmList = document.querySelector("#llm-document-list");
    if (batchItems.length && batchList) {
      batchList.hidden = false;
      document.querySelector("#batch-document-section-title")?.removeAttribute("hidden");
      batchList.insertAdjacentHTML("beforeend", batchItems.map(item => documentRow(item)).join(""));
      const badge = document.querySelector("#batch-document-loaded-count");
      if (badge) badge.textContent = String(batchList.querySelectorAll(".document-row").length);
    }
    if (llmItems.length && llmList) {
      llmList.querySelector(".document-empty-state")?.remove();
      llmList.insertAdjacentHTML("beforeend", llmItems.map(item => documentRow(item)).join(""));
      const badge = document.querySelector("#llm-document-loaded-count");
      if (badge) badge.textContent = String(llmList.querySelectorAll(".document-row").length);
    }
    const total = pageTotal(data, offset + items.length);
    const nextOffset = offset + items.length;
    const count = document.querySelector("#session-document-count");
    if (count) count.textContent = String(total);
    updateSecondaryPagination("#document-pagination", button, nextOffset, total);
    if (!items.length) document.querySelector("#document-pagination")?.setAttribute("hidden", "");
    bindSessionDocuments(sessionId);
  } catch (err) {
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

function bindSessionDocuments(sessionId) {
  document.querySelectorAll(".load-more-attachments").forEach(button => bindOnce(button, "attachments-load-more", "click", () => void loadMoreAttachments(sessionId, button)));
  document.querySelectorAll(".load-more-documents").forEach(button => bindOnce(button, "documents-load-more", "click", () => void loadMoreDocuments(sessionId, button)));

  bindOnce(document.querySelector("#attachment-upload-form"), "attachment-upload", "submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const file = form.elements.namedItem("file")?.files?.[0];
    if (!file) return showToast("Choisis un fichier à attacher.", true);
    const submit = form.querySelector('button[type="submit"]');
    beginUiInteraction("attachment-upload");
    if (submit) submit.disabled = true;
    try {
      const contentBase64 = await fileToBase64(file);
      const fd = new FormData(form);
      const isEml = /\.eml$/i.test(file.name) || file.type === "message/rfc822";
      const result = await api.addAttachment(sessionId, {
        filename: file.name,
        content_base64: contentBase64,
        mime_type: isEml ? "message/rfc822" : (file.type || undefined),
        kind: isEml ? "source_document" : (fd.get("kind")?.toString() || "source_document"),
        enabled_for_llm: fd.get("enabled_for_llm") === "on",
      });
      state.pendingInvalidations.add("sessions.changed");
      if (isEml && result?.extraction_status === "ready") showToast("E-mail .eml extrait localement et ajouté comme contexte de la session.");
      else if (isEml && result?.extraction_status === "error") showToast(`E-mail ajouté, mais son extraction a échoué${result?.extraction_error ? ` : ${result.extraction_error}` : "."}`, true);
      else if (isEml) showToast(`E-mail .eml ajouté · extraction ${result?.extraction_status || "en cours"}.`);
      else showToast("Pièce jointe ajoutée localement à la session.");
    } catch (err) {
      const friendly = err.status === 413 ? "La pièce jointe dépasse la taille acceptée par le backend." : err.message;
      showToast(friendly, true);
    } finally {
      if (submit) submit.disabled = false;
      endUiInteraction("attachment-upload");
    }
  });

  document.querySelectorAll(".toggle-attachment").forEach(button => bindOnce(button, "attachment-toggle", "click", async () => {
    const attachmentId = Number(button.dataset.attachmentId || 0);
    const enabled = button.dataset.enabled === "true";
    if (!attachmentId) return;
    beginUiInteraction("attachment-toggle");
    button.disabled = true;
    try {
      await api.setAttachmentEnabled(attachmentId, !enabled);
      state.pendingInvalidations.add("sessions.changed");
      showToast(!enabled ? "Pièce jointe activée pour le contexte LLM." : "Pièce jointe retirée du contexte LLM.");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      endUiInteraction("attachment-toggle");
    }
  }));

  document.querySelectorAll(".delete-attachment").forEach(button => bindOnce(button, "attachment-delete", "click", async () => {
    const attachmentId = Number(button.dataset.attachmentId || 0);
    if (!attachmentId || !await confirmAction({
      title: "Supprimer la pièce jointe",
      message: "Supprimer cette pièce jointe de la session ?",
      confirmLabel: "Supprimer",
      destructive: true,
    })) return;
    beginUiInteraction("attachment-delete");
    button.disabled = true;
    try {
      await api.deleteAttachment(attachmentId);
      state.pendingInvalidations.add("sessions.changed");
      showToast("Pièce jointe supprimée.");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      endUiInteraction("attachment-delete");
    }
  }));

  const runDocumentGeneration = async (payload, button) => {
    beginUiInteraction("document-generation");
    if (button) {
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
    }
    try {
      const job = await api.generateSessionDocument(sessionId, payload);
      state.pendingInvalidations.add("sessions.changed");
      upsertDocumentJob(job);
      const jobState = documentJobStateMeta(job);
      if (jobState.value === "completed") {
        showToast(job?.reused ? `${documentJobLabel(payload.mode)} déjà disponible.` : `${documentJobLabel(payload.mode)} terminé.`);
        await refreshRouteInPlace({ preserveScroll: true });
      } else if (jobState.value === "retry_wait") {
        showToast(`${documentJobLabel(payload.mode)} planifié · nouvel essai géré par le backend.`);
      } else {
        showToast(`${documentJobLabel(payload.mode)} planifié · suivi dans la file documentaire.`);
      }
      scheduleDocumentJobPolling(sessionId);
    } catch (err) {
      const friendly = err.code === "empty_transcript" || err.status === 409
        ? "Le backend ne peut pas générer de document avec un transcript vide ou dans l’état actuel."
        : err.message;
      showToast(friendly, true);
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute("aria-busy");
      }
      endUiInteraction("document-generation");
    }
  };

  document.querySelectorAll(".quick-generate-document").forEach(button => bindOnce(button, "document-generate-quick", "click", () => {
    void runDocumentGeneration({ mode: button.dataset.mode || "summary", force: false }, button);
  }));
  bindOnce(document.querySelector("#document-generate-form"), "document-generate-form", "submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const fd = new FormData(form);
    const payload = {
      mode: fd.get("mode")?.toString() || "conversation",
      force: fd.get("force") === "on",
    };
    const prompt = fd.get("prompt")?.toString().trim();
    if (prompt) payload.prompt = prompt;
    await runDocumentGeneration(payload, form.querySelector('button[type="submit"]'));
  });

  const documentDialog = document.querySelector("#session-document-dialog");
  bindOnce(documentDialog, "session-document-close", "close", () => endUiInteraction("session-document"));
  bindOnce(document.querySelector("#close-session-document"), "session-document-close-button", "click", () => documentDialog?.close());

  const handleDocumentAction = async (button, action) => {
    const documentId = Number(button?.dataset?.documentId || documentDialog?.dataset.documentId || 0);
    if (!documentId) return;
    button.disabled = true;
    try {
      const doc = await loadSessionDocument(documentId);
      if (action === "copy") await copyMarkdown(doc);
      else downloadMarkdown(doc);
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    } finally {
      button.disabled = false;
    }
  };

  document.querySelectorAll(".copy-session-document").forEach(button => bindOnce(button, "document-copy", "click", () => void handleDocumentAction(button, "copy")));
  document.querySelectorAll(".download-session-document").forEach(button => bindOnce(button, "document-download", "click", () => void handleDocumentAction(button, "download")));
  bindOnce(document.querySelector("#copy-open-session-document"), "document-dialog-copy", "click", event => void handleDocumentAction(event.currentTarget, "copy"));
  bindOnce(document.querySelector("#download-open-session-document"), "document-dialog-download", "click", event => void handleDocumentAction(event.currentTarget, "download"));

  document.querySelectorAll(".open-session-document").forEach(button => bindOnce(button, "document-open", "click", async () => {
    const documentId = Number(button.dataset.documentId || 0);
    if (!documentId) return;
    beginUiInteraction("session-document");
    const content = document.querySelector("#session-document-content");
    const meta = document.querySelector("#session-document-meta");
    const copyButton = document.querySelector("#copy-open-session-document");
    const downloadButton = document.querySelector("#download-open-session-document");
    if (content) content.textContent = "Chargement…";
    if (meta) meta.textContent = "";
    if (copyButton) copyButton.disabled = true;
    if (downloadButton) downloadButton.disabled = true;
    if (documentDialog) documentDialog.dataset.documentId = String(documentId);
    documentDialog?.showModal();
    try {
      const doc = await loadSessionDocument(documentId);
      if (content) content.textContent = doc.markdown || "";
      if (meta) {
        const variant = documentVariantMeta(doc);
        meta.innerHTML = `<span>${esc(doc.mode || "document")}</span>${doc?.variant ? `<span class="badge ${variant.tone}">${esc(variant.label)}</span>` : ""}<span>${esc(doc.model || "modèle inconnu")}</span><span>${esc(fmtDate(doc.created_at, { timeStyle: "short" }))}</span><span>source ${esc(doc.source_hash || "—")}</span>`;
      }
      if (copyButton) copyButton.disabled = false;
      if (downloadButton) downloadButton.disabled = false;
    } catch (err) {
      if (content) content.textContent = `Erreur : ${err.message}${err.requestId ? `\nrequest_id: ${err.requestId}` : ""}`;
    }
  }));

  const requestedDocumentId = Number(new URLSearchParams(location.search).get("document_id") || 0);
  if (requestedDocumentId && documentDialog?.dataset.autoOpenedDocumentId !== String(requestedDocumentId)) {
    documentDialog.dataset.autoOpenedDocumentId = String(requestedDocumentId);
    requestAnimationFrame(() => document.querySelector(`.open-session-document[data-document-id="${CSS.escape(String(requestedDocumentId))}"]`)?.click());
  }

  scheduleDocumentJobPolling(sessionId);
}

  return {
    attachmentsPanel,
    documentsPanel,
    sessionDocumentDialog,
    bindSessionDocuments,
  };
}
