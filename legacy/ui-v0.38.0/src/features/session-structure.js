
export function nearestSessionSplitBoundaryIndex(boundaries = [], targetMs = 0) {
  if (!Array.isArray(boundaries) || !boundaries.length) return -1;
  const target = Number(targetMs) || 0;
  let low = 0;
  let high = boundaries.length - 1;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    const value = Number(boundaries[mid]?.started_at_ms ?? 0);
    if (value < target) low = mid + 1;
    else high = mid;
  }
  if (low === 0) return 0;
  const previous = low - 1;
  const currentDistance = Math.abs(Number(boundaries[low]?.started_at_ms ?? 0) - target);
  const previousDistance = Math.abs(Number(boundaries[previous]?.started_at_ms ?? 0) - target);
  return previousDistance <= currentDistance ? previous : low;
}

export function splitBoundaryClock(startedAt, offsetMs = 0) {
  const start = new Date(startedAt || 0);
  if (!Number.isFinite(start.getTime())) return "—";
  const date = new Date(start.getTime() + Math.max(0, Number(offsetMs) || 0));
  return new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).format(date);
}

function splitClockValue(startedAt, offsetMs = 0) {
  const start = new Date(startedAt || 0);
  if (!Number.isFinite(start.getTime())) return "";
  const date = new Date(start.getTime() + Math.max(0, Number(offsetMs) || 0));
  return [date.getHours(), date.getMinutes(), date.getSeconds()].map(value => String(value).padStart(2, "0")).join(":");
}

function splitOffsetFromClock(startedAt, value, maxOffsetMs = 0) {
  const start = new Date(startedAt || 0);
  const match = /^(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(value || ""));
  if (!Number.isFinite(start.getTime()) || !match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  const seconds = Number(match[3] || 0);
  const startMs = start.getTime();
  const endMs = startMs + Math.max(0, Number(maxOffsetMs) || 0);
  const candidates = [];
  for (let dayShift = -1; dayShift <= 2; dayShift += 1) {
    const candidate = new Date(start);
    candidate.setDate(candidate.getDate() + dayShift);
    candidate.setHours(hours, minutes, seconds, 0);
    const candidateMs = candidate.getTime();
    if (candidateMs >= startMs && candidateMs <= endMs) candidates.push(candidateMs - startMs);
  }
  if (candidates.length) return candidates[0];
  const sameDay = new Date(start);
  sameDay.setHours(hours, minutes, seconds, 0);
  return Math.max(0, Math.min(Math.max(0, Number(maxOffsetMs) || 0), sameDay.getTime() - startMs));
}

/**
 * Édition structurelle des sessions (CCR-038 + CCR-044 / API 1.21).
 *
 * Cette feature ne déplace jamais elle-même segments ou médias : elle collecte
 * l'intention utilisateur, impose le dry-run contractuel puis délègue la
 * mutation atomique au backend.
 */
export function createSessionStructureFeature({
  api,
  hasOperation,
  CONTRACT_PATHS,
  esc,
  fmtDate,
  fmtDuration,
  apiItems,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  confirmAction,
  navigate,
}) {
  const supportsSplit = () => hasOperation("POST", CONTRACT_PATHS.sessionSplit);
  const supportsMerge = () => hasOperation("POST", CONTRACT_PATHS.sessionsMerge);

  function sessionStructureDialogs(session = {}) {
    if (!supportsSplit() && !supportsMerge()) return "";
    const closed = session?.status === "closed";
    const superseded = Boolean(session?.superseded_by_operation_id);
    const disabledReason = !closed
      ? "Les opérations structurelles sont réservées aux sessions fermées."
      : superseded
        ? "Cette session a déjà été remplacée par une opération structurelle."
        : "";
    return `
      ${supportsSplit() ? `<dialog id="session-split-dialog" class="structure-dialog"><form id="session-split-form">
        <div class="dialog__head"><h2>Couper la session en deux</h2></div>
        <div class="dialog__body">
          <p>Choisis la première ligne de la partie droite. Le backend prévisualise puis réalise la découpe de façon atomique ; l'audio n'est jamais manipulé dans le navigateur.</p>
          ${disabledReason ? `<div class="alert warn">${esc(disabledReason)}</div>` : ""}
          <div class="session-split-picker" id="session-split-picker" hidden>
            <div class="grid two session-split-time-row">
              <div class="field"><label for="session-split-clock">Heure visée</label><input class="input split-clock-input" id="session-split-clock" type="time" step="1" ${disabledReason ? "disabled" : ""} /><span class="muted">Saisis l’heure, puis l’UI choisit la frontière de segment la plus proche.</span></div>
              <div class="field"><label for="session-split-range">Approche rapide</label><input id="session-split-range" class="session-split-range" type="range" min="0" max="0" step="1" value="0" ${disabledReason ? "disabled" : ""} /><div class="split-range-ends"><span id="session-split-range-start">—</span><span id="session-split-range-end">—</span></div></div>
            </div>
            <div class="split-nudge-actions" aria-label="Ajuster l’heure de coupe">
              <button class="btn small ghost split-boundary-nudge" type="button" data-delta-ms="-900000">−15 min</button><button class="btn small ghost split-boundary-nudge" type="button" data-delta-ms="-300000">−5 min</button><button class="btn small ghost split-boundary-nudge" type="button" data-delta-ms="-60000">−1 min</button>
              <button class="btn small ghost split-boundary-nudge" type="button" data-delta-ms="60000">+1 min</button><button class="btn small ghost split-boundary-nudge" type="button" data-delta-ms="300000">+5 min</button><button class="btn small ghost split-boundary-nudge" type="button" data-delta-ms="900000">+15 min</button>
            </div>
            <div id="session-split-current" class="split-boundary-current" aria-live="polite"></div>
            <div id="session-split-nearby" class="split-boundary-nearby" aria-label="Frontières proches"></div>
          </div>
          <details class="tool-details split-boundary-exact"><summary>Choisir une frontière exacte</summary><div class="field"><label for="session-split-boundary">Segment de début de la partie droite</label><select class="select" id="session-split-boundary" name="before_segment_id" ${disabledReason ? "disabled" : ""}><option value="">Chargement des frontières…</option></select></div></details>
          <div class="grid two"><div class="field"><label for="session-split-left-title">Titre partie gauche <span class="muted">(optionnel)</span></label><input class="input" id="session-split-left-title" name="left_title" /></div><div class="field"><label for="session-split-right-title">Titre partie droite <span class="muted">(optionnel)</span></label><input class="input" id="session-split-right-title" name="right_title" /></div></div>
          <div id="session-split-preview" class="structure-preview" hidden aria-live="polite"></div>
        </div>
        <div class="dialog__foot"><button class="btn ghost" id="cancel-session-split" type="button">Annuler</button><button class="btn secondary" id="preview-session-split" type="submit" ${disabledReason ? "disabled" : ""}>Prévisualiser</button><button class="btn danger" id="confirm-session-split" type="button" disabled>Couper la session</button></div>
      </form></dialog>` : ""}
      ${supportsMerge() ? `<dialog id="session-merge-dialog" class="structure-dialog"><form id="session-merge-form">
        <div class="dialog__head"><h2>Regrouper deux sessions</h2></div>
        <div class="dialog__body">
          <p>Le regroupement crée une nouvelle session et conserve les deux sources pour audit. Documents, PJ et batchs restent attachés aux sources.</p>
          ${disabledReason ? `<div class="alert warn">${esc(disabledReason)}</div>` : ""}
          <div class="field"><label for="session-merge-target">Session à regrouper</label><select class="select" id="session-merge-target" name="target_session_id" ${disabledReason ? "disabled" : ""}><option value="">Chargement des sessions fermées…</option></select></div>
          <div class="field"><label for="session-merge-order">Ordre</label><select class="select" id="session-merge-order" name="order_mode"><option value="chronological">Chronologique (recommandé)</option><option value="current-first">Session actuelle puis sélectionnée</option><option value="other-first">Session sélectionnée puis actuelle</option></select></div>
          <div class="field"><label for="session-merge-title">Titre de la session résultante <span class="muted">(optionnel)</span></label><input class="input" id="session-merge-title" name="title" /></div>
          <div id="session-merge-preview" class="structure-preview" hidden aria-live="polite"></div>
        </div>
        <div class="dialog__foot"><button class="btn ghost" id="cancel-session-merge" type="button">Annuler</button><button class="btn secondary" id="preview-session-merge" type="submit" ${disabledReason ? "disabled" : ""}>Prévisualiser</button><button class="btn danger" id="confirm-session-merge" type="button" disabled>Regrouper les sessions</button></div>
      </form></dialog>` : ""}`;
  }

  function structureWarnings(items = []) {
    if (!Array.isArray(items) || !items.length) return "";
    return `<div class="alert warn"><strong>Avertissements</strong><ul>${items.map(item => `<li>${esc(item)}</li>`).join("")}</ul></div>`;
  }

  function splitPreviewHtml(result = {}) {
    const left = result.left || {};
    const right = result.right || {};
    return `<div class="grid two">
      <div class="panel compact-panel"><div class="panel__body"><strong>Partie gauche</strong><div class="meta"><span>${esc(left.segment_count ?? 0)} segment(s)</span><span>${esc(fmtDuration(left.duration_ms ?? 0))}</span><span>${left.audio_available ? "audio disponible" : "transcript uniquement"}</span></div></div></div>
      <div class="panel compact-panel"><div class="panel__body"><strong>Partie droite</strong><div class="meta"><span>${esc(right.segment_count ?? 0)} segment(s)</span><span>${esc(fmtDuration(right.duration_ms ?? 0))}</span><span>${right.audio_available ? "audio disponible" : "transcript uniquement"}</span></div></div></div>
    </div>
    <div class="meta"><span>Frontière : ${esc(fmtDuration(result.cut_at_ms ?? 0))}</span><span>${esc(result.documents_preserved_on_source ?? 0)} document(s) conservé(s) sur la source</span><span>${esc(result.attachments_preserved_on_source ?? 0)} PJ conservée(s)</span><span>${esc(result.batch_transcriptions_preserved_on_source ?? 0)} batch(s) conservé(s)</span>${result.new_batch_required ? "<span>nouveau batch requis pour les résultats</span>" : ""}</div>
    ${structureWarnings(result.warnings)}`;
  }

  function mergePreviewHtml(result = {}) {
    const compatible = result.compatible !== false;
    const resultInfo = result.result || {};
    const pending = Array.isArray(result.pending_batch_jobs_to_cancel) ? result.pending_batch_jobs_to_cancel : [];
    const blockers = Array.isArray(result.blockers) ? result.blockers : [];
    return `<div class="alert ${compatible ? "" : "error"}"><strong>${compatible ? "Sessions compatibles" : "Regroupement impossible"}</strong>${compatible ? " Le backend peut créer une nouvelle session sans modifier les sources." : " Corrige les incompatibilités avant de continuer."}</div>
      ${pending.length ? `<div class="alert warn compact-alert"><strong>${esc(pending.length)} batch(s) pending seront annulés</strong><span>Ils seront marqués comme supersédés par le merge. ${result.new_batch_will_be_enqueued ? "Un nouveau batch sera enfilé sur la session fusionnée si sa couverture audio est complète." : "Aucun nouveau batch automatique n’est annoncé par ce dry-run."}</span></div>` : ""}
      ${blockers.length ? `<div class="alert error compact-alert"><strong>Traitement incompatible en cours</strong><span>${blockers.map(item => `${item.kind || "job"} ${item.job_id || ""} (${item.state || "—"})`).join(" · ")}</span></div>` : ""}
      ${Array.isArray(result.incompatibilities) && result.incompatibilities.length ? `<ul>${result.incompatibilities.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}
      <div class="meta"><span>${esc(result.segment_count ?? resultInfo.segment_count ?? "—")} segment(s)</span><span>${esc(result.documents_preserved_on_sources ?? 0)} document(s) conservé(s) sur les sources</span><span>${esc(result.attachments_preserved_on_sources ?? 0)} PJ conservée(s)</span><span>${esc(result.batch_transcriptions_preserved_on_sources ?? 0)} batch(s) conservé(s)</span>${result.new_batch_required ? "<span>nouveau batch requis</span>" : ""}${result.new_batch_will_be_enqueued ? "<span>nouveau batch automatiquement enfilé</span>" : ""}${resultInfo.audio_available === false ? "<span>résultat transcript-only</span>" : ""}</div>
      ${structureWarnings(result.warnings)}`;
  }

  function mergeConfirmationDetails(preview = {}) {
    const pending = Array.isArray(preview.pending_batch_jobs_to_cancel) ? preview.pending_batch_jobs_to_cancel : [];
    const parts = ["Les deux sessions sources restent conservées et deviennent historiques. Leurs documents/PJ et batchs terminés ne sont pas déplacés."];
    if (pending.length) parts.push(`${pending.length} batch(s) pending seront annulés comme supersédés par le merge.`);
    if (preview.new_batch_will_be_enqueued) parts.push("Un nouveau batch sera automatiquement enfilé sur la session regroupée si l’audio complet est disponible.");
    return parts.join(" ");
  }

  async function offerCancelMergeBlockers(error) {
    const blockers = Array.isArray(error?.details?.blockers) ? error.details.blockers : [];
    const batchBlockers = blockers.filter(item => item?.kind === "batch_transcription" && ["running", "cancelling"].includes(String(item?.state || "").toLowerCase()) && item?.job_id);
    if (!batchBlockers.length || !hasOperation("POST", CONTRACT_PATHS.batchCancel)) return false;
    const confirmed = await confirmAction({
      title: "Batch en cours : merge temporairement bloqué",
      message: `${batchBlockers.length} batch(s) running/cancelling empêchent le regroupement. Demander leur arrêt ?`,
      details: "L’arrêt est coopératif et peut rester temporairement en état cancelling. Relance ensuite le dry-run du merge lorsque les jobs sont annulés.",
      confirmLabel: "Arrêter les batchs",
      destructive: true,
    });
    if (!confirmed) return true;
    for (const blocker of batchBlockers) await api.cancelBatchTranscription(blocker.job_id);
    showToast("Arrêt des batchs demandé. Attends leur état cancelled puis relance la prévisualisation du merge.");
    return true;
  }

  async function loadClosedSessions() {
    const items = [];
    let offset = 0;
    while (true) {
      const data = await api.sessions({ status: "closed", limit: 200, offset });
      const pageItems = apiItems(data, "sessions");
      items.push(...pageItems);
      const total = Number(data?.page?.total ?? items.length);
      offset += pageItems.length;
      if (!pageItems.length || pageItems.length < 200 || offset >= total) break;
    }
    return items;
  }

  function resetPreview(form, preview, confirmButton) {
    if (preview) { preview.hidden = true; preview.innerHTML = ""; }
    if (confirmButton) confirmButton.disabled = true;
    if (form) {
      delete form.dataset.previewRequest;
      delete form.dataset.previewResult;
    }
  }

  async function bindSessionStructure(sessionId, session = {}) {
    const closed = session?.status === "closed";
    const superseded = Boolean(session?.superseded_by_operation_id);
    if (!closed || superseded) return;

    if (supportsSplit()) {
      const dialog = document.querySelector("#session-split-dialog");
      const form = document.querySelector("#session-split-form");
      const select = document.querySelector("#session-split-boundary");
      const picker = document.querySelector("#session-split-picker");
      const range = document.querySelector("#session-split-range");
      const clock = document.querySelector("#session-split-clock");
      const current = document.querySelector("#session-split-current");
      const nearby = document.querySelector("#session-split-nearby");
      const preview = document.querySelector("#session-split-preview");
      const confirmButton = document.querySelector("#confirm-session-split");
      let boundariesLoaded = false;
      let boundaries = [];

      const boundaryLabel = item => `${splitBoundaryClock(session?.started_at, item?.started_at_ms)} · ${fmtDuration(item?.started_at_ms ?? 0)} · segment #${item?.id ?? "—"}`;
      const selectBoundary = (index, { syncClock = true } = {}) => {
        if (!boundaries.length || !select) return;
        const boundedIndex = Math.max(0, Math.min(boundaries.length - 1, Number(index) || 0));
        const item = boundaries[boundedIndex];
        select.value = String(item.id);
        if (range) range.value = String(Number(item.started_at_ms ?? 0));
        if (clock && syncClock) clock.value = splitClockValue(session?.started_at, item.started_at_ms);
        if (current) current.innerHTML = `<strong>Coupe retenue : ${esc(splitBoundaryClock(session?.started_at, item.started_at_ms))}</strong><span>${esc(fmtDuration(item.started_at_ms ?? 0))} après le début · segment #${esc(item.id)}</span><span class="muted">${esc(String(item.text || "").replace(/\s+/g, " ").slice(0, 160) || "Segment sans texte")}</span>`;
        if (nearby) {
          const from = Math.max(0, boundedIndex - 2);
          const to = Math.min(boundaries.length, boundedIndex + 3);
          nearby.innerHTML = boundaries.slice(from, to).map((candidate, offset) => {
            const candidateIndex = from + offset;
            return `<button class="split-nearby-boundary${candidateIndex === boundedIndex ? " is-selected" : ""}" type="button" data-boundary-index="${candidateIndex}" title="Couper avant le segment #${esc(candidate.id)}"><span>${esc(splitBoundaryClock(session?.started_at, candidate.started_at_ms))}</span><small>${esc(fmtDuration(candidate.started_at_ms ?? 0))}</small></button>`;
          }).join("");
        }
        resetPreview(form, preview, confirmButton);
      };

      const selectNearestOffset = targetMs => {
        const index = nearestSessionSplitBoundaryIndex(boundaries, targetMs);
        if (index >= 0) selectBoundary(index);
      };

      document.querySelector("#split-session")?.addEventListener("click", async () => {
        beginUiInteraction("session-structure-split");
        dialog?.showModal();
        if (!select || boundariesLoaded) return;
        select.disabled = true;
        try {
          const data = await api.transcript(sessionId, "segments");
          const segments = apiItems(data, "segments").filter(item => item?.id != null && item?.is_duplicate !== true);
          boundaries = segments.slice(1).sort((a, b) => Number(a?.started_at_ms ?? 0) - Number(b?.started_at_ms ?? 0));
          select.innerHTML = boundaries.length
            ? boundaries.map(item => `<option value="${esc(item.id)}">${esc(boundaryLabel(item))} · ${esc(String(item.text || "").replace(/\s+/g, " ").slice(0, 90))}</option>`).join("")
            : `<option value="">Aucune frontière disponible</option>`;
          select.disabled = !boundaries.length;
          if (picker) picker.hidden = !boundaries.length;
          if (range && boundaries.length) { range.min = String(Number(boundaries[0]?.started_at_ms ?? 0)); range.max = String(Number(boundaries[boundaries.length - 1]?.started_at_ms ?? 0)); range.step = "1000"; range.value = range.min; }
          const first = boundaries[0];
          const last = boundaries[boundaries.length - 1];
          const startLabel = document.querySelector("#session-split-range-start");
          const endLabel = document.querySelector("#session-split-range-end");
          if (startLabel && first) startLabel.textContent = splitBoundaryClock(session?.started_at, first.started_at_ms);
          if (endLabel && last) endLabel.textContent = splitBoundaryClock(session?.started_at, last.started_at_ms);
          if (boundaries.length) selectBoundary(Math.floor((boundaries.length - 1) / 2));
          boundariesLoaded = true;
        } catch (err) {
          select.innerHTML = `<option value="">Impossible de charger les frontières</option>`;
          showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        }
      });
      dialog?.addEventListener("close", () => endUiInteraction("session-structure-split"));
      document.querySelector("#cancel-session-split")?.addEventListener("click", () => dialog?.close());
      range?.addEventListener("input", () => selectNearestOffset(Number(range.value || 0)));
      clock?.addEventListener("change", () => {
        const maxOffset = Number(boundaries[boundaries.length - 1]?.started_at_ms ?? 0);
        const target = splitOffsetFromClock(session?.started_at, clock.value, maxOffset);
        if (target != null) selectNearestOffset(target);
      });
      select?.addEventListener("change", () => {
        const index = boundaries.findIndex(item => String(item.id) === String(select.value));
        if (index >= 0) selectBoundary(index);
      });
      document.querySelectorAll(".split-boundary-nudge").forEach(button => button.addEventListener("click", () => {
        if (!boundaries.length) return;
        const currentOffset = Number(range?.value || boundaries[0]?.started_at_ms || 0);
        selectNearestOffset(currentOffset + Number(button.dataset.deltaMs || 0));
      }));
      nearby?.addEventListener("click", event => {
        const button = event.target?.closest?.("[data-boundary-index]");
        if (button) selectBoundary(Number(button.dataset.boundaryIndex || 0));
      });
      form?.addEventListener("input", event => {
        if (event.target === range || event.target === clock || event.target === select) return;
        resetPreview(form, preview, confirmButton);
      });
      form?.addEventListener("submit", async event => {
        event.preventDefault();
        const beforeSegmentId = Number(select?.value || 0);
        if (!beforeSegmentId) return;
        const leftTitle = document.querySelector("#session-split-left-title")?.value?.trim() || "";
        const rightTitle = document.querySelector("#session-split-right-title")?.value?.trim() || "";
        const request = { before_segment_id: beforeSegmentId, dry_run: true, ...(leftTitle ? { left_title: leftTitle } : {}), ...(rightTitle ? { right_title: rightTitle } : {}) };
        const submit = document.querySelector("#preview-session-split");
        if (submit) submit.disabled = true;
        try {
          const result = await api.splitSession(sessionId, request);
          if (preview) { preview.hidden = false; preview.innerHTML = splitPreviewHtml(result); }
          form.dataset.previewRequest = JSON.stringify({ ...request, dry_run: false });
          if (confirmButton) confirmButton.disabled = false;
          showToast("Prévisualisation de la découpe prête.");
        } catch (err) {
          showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        } finally { if (submit) submit.disabled = false; }
      });
      confirmButton?.addEventListener("click", async () => {
        if (!form?.dataset.previewRequest) return;
        const request = JSON.parse(form.dataset.previewRequest);
        if (!await confirmAction({ title: "Couper la session", message: "Créer deux nouvelles sessions à partir de cette frontière ?", details: "La session source, ses documents/PJ et ses batchs restent conservés pour audit.", confirmLabel: "Créer les deux sessions", destructive: true })) return;
        confirmButton.disabled = true;
        try {
          const result = await api.splitSession(sessionId, request);
          const ids = result?.result_session_ids || [result?.left_session_id, result?.right_session_id].filter(Boolean);
          showToast(`Session découpée${ids.length ? ` · ${ids.length} session(s) créée(s)` : ""}.`);
          dialog?.close();
          if (ids[0]) navigate(`/sessions/${ids[0]}`); else navigate("/");
        } catch (err) {
          confirmButton.disabled = false;
          showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        }
      });
    }

    if (supportsMerge()) {
      const dialog = document.querySelector("#session-merge-dialog");
      const form = document.querySelector("#session-merge-form");
      const select = document.querySelector("#session-merge-target");
      const orderSelect = document.querySelector("#session-merge-order");
      const preview = document.querySelector("#session-merge-preview");
      const confirmButton = document.querySelector("#confirm-session-merge");
      let candidatesLoaded = false;
      let candidates = [];

      const computeOrder = targetId => {
        const mode = orderSelect?.value || "chronological";
        if (mode === "current-first") return [Number(sessionId), Number(targetId)];
        if (mode === "other-first") return [Number(targetId), Number(sessionId)];
        const target = candidates.find(item => Number(item.id) === Number(targetId));
        const currentAt = new Date(session?.started_at || 0).getTime();
        const targetAt = new Date(target?.started_at || 0).getTime();
        return targetAt < currentAt ? [Number(targetId), Number(sessionId)] : [Number(sessionId), Number(targetId)];
      };

      document.querySelector("#merge-session")?.addEventListener("click", async () => {
        beginUiInteraction("session-structure-merge");
        dialog?.showModal();
        if (!select || candidatesLoaded) return;
        select.disabled = true;
        try {
          candidates = (await loadClosedSessions())
            .filter(item => Number(item.id) !== Number(sessionId) && !item?.superseded_by_operation_id)
            .sort((a, b) => new Date(a.started_at || 0) - new Date(b.started_at || 0));
          select.innerHTML = candidates.length
            ? `<option value="">Choisir une session…</option>${candidates.map(item => `<option value="${esc(item.id)}">${esc(fmtDate(item.started_at))} · #${esc(item.id)} · ${esc(item.title || "Conversation sans titre")}</option>`).join("")}`
            : `<option value="">Aucune autre session fermée disponible</option>`;
          select.disabled = !candidates.length;
          candidatesLoaded = true;
        } catch (err) {
          select.innerHTML = `<option value="">Impossible de charger les sessions</option>`;
          showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        }
      });
      dialog?.addEventListener("close", () => endUiInteraction("session-structure-merge"));
      document.querySelector("#cancel-session-merge")?.addEventListener("click", () => dialog?.close());
      form?.addEventListener("input", () => resetPreview(form, preview, confirmButton));
      form?.addEventListener("submit", async event => {
        event.preventDefault();
        const targetId = Number(select?.value || 0);
        if (!targetId) return;
        const title = document.querySelector("#session-merge-title")?.value?.trim() || "";
        const request = { session_ids: [Number(sessionId), targetId], order: computeOrder(targetId), dry_run: true, ...(title ? { title } : {}) };
        const submit = document.querySelector("#preview-session-merge");
        if (submit) submit.disabled = true;
        try {
          const result = await api.mergeSessions(request);
          if (preview) { preview.hidden = false; preview.innerHTML = mergePreviewHtml(result); }
          form.dataset.previewResult = JSON.stringify(result || {});
          if (result?.compatible !== false) {
            form.dataset.previewRequest = JSON.stringify({ ...request, dry_run: false });
            if (confirmButton) confirmButton.disabled = false;
          }
          showToast(result?.compatible === false ? "Le backend signale des incompatibilités." : "Prévisualisation du regroupement prête.", result?.compatible === false);
        } catch (err) {
          if (!await offerCancelMergeBlockers(err)) showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        } finally { if (submit) submit.disabled = false; }
      });
      confirmButton?.addEventListener("click", async () => {
        if (!form?.dataset.previewRequest) return;
        const request = JSON.parse(form.dataset.previewRequest);
        const previewResult = form.dataset.previewResult ? JSON.parse(form.dataset.previewResult) : {};
        if (!await confirmAction({ title: "Regrouper les sessions", message: "Créer une nouvelle session regroupant ces deux sources ?", details: mergeConfirmationDetails(previewResult), confirmLabel: "Créer la session regroupée", destructive: true })) return;
        confirmButton.disabled = true;
        try {
          const result = await api.mergeSessions(request);
          const resultId = result?.result_session_id || result?.result_session_ids?.[0];
          showToast(`Sessions regroupées.${result?.new_batch ? " Nouveau batch enfilé sur la session résultante." : ""}`);
          dialog?.close();
          if (resultId) navigate(`/sessions/${resultId}`); else navigate("/");
        } catch (err) {
          confirmButton.disabled = false;
          showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        }
      });
    }
  }

  function structureHistoryRow(item) {
    const sources = Array.isArray(item.source_session_ids) ? item.source_session_ids : [];
    const results = Array.isArray(item.result_session_ids) ? item.result_session_ids : [];
    return `<article class="structure-history-row"><div><strong>${item.operation_type === "split" ? "Découpe" : "Regroupement"}</strong><div class="meta"><span>${esc(fmtDate(item.created_at))}</span><span>${esc(item.state || "—")}</span><span class="code">${esc(item.id)}</span></div></div><div class="meta"><span>Sources : ${sources.map(id => `<a href="/sessions/${esc(id)}" data-link>#${esc(id)}</a>`).join(", ") || "—"}</span><span>Résultats : ${results.map(id => `<a href="/sessions/${esc(id)}" data-link>#${esc(id)}</a>`).join(", ") || "—"}</span></div>${item.last_error ? `<div class="alert error compact-alert">${esc(item.last_error)}</div>` : ""}</article>`;
  }

  function sessionStructureOperationsPanel(data) {
    const items = apiItems(data, "operations").slice().sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
    if (!items.length) return "";
    const page = data?.page || {};
    const limit = Number(page.limit || 12);
    const offset = Number(page.offset || 0);
    const total = Number(page.total ?? items.length);
    const hasMore = total > offset + items.length;
    return `<section class="panel structure-history-panel"><div class="panel__head"><div><h2>Historique structurel</h2><p class="muted">Découpes et regroupements récents. Les sessions sources restent conservées pour audit.</p></div><span class="badge neutral" id="structure-history-count">${esc(total)}</span></div><div class="panel__body"><div class="structure-history-list" id="structure-history-list">${items.map(structureHistoryRow).join("")}</div><div class="secondary-pagination" id="structure-history-pagination" ${hasMore ? "" : "hidden"}><span class="muted">${esc(Math.min(offset + items.length, total))} / ${esc(total)} chargée(s)</span><button class="btn small secondary" id="load-more-structure-history" type="button" data-limit="${esc(limit)}" data-offset="${esc(offset + items.length)}">Charger la suite</button></div></div></section>`;
  }

  function bindStructureHistoryLinks(root) {
    root?.querySelectorAll?.("a[data-link]").forEach(link => {
      if (link.dataset.structureHistoryBound === "1") return;
      link.dataset.structureHistoryBound = "1";
      link.addEventListener("click", event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        navigate(link.getAttribute("href"));
      });
    });
  }

  function bindSessionStructureOperationsPagination() {
    const button = document.querySelector("#load-more-structure-history");
    if (!button || button.dataset.paginationBound === "1") return;
    button.dataset.paginationBound = "1";
    button.addEventListener("click", async () => {
      const limit = Math.max(1, Math.min(200, Number(button.dataset.limit || 12)));
      const offset = Math.max(0, Number(button.dataset.offset || 0));
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      try {
        const data = await api.sessionStructureOperations({ limit, offset });
        const items = apiItems(data, "operations").slice().sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
        const list = document.querySelector("#structure-history-list");
        if (list && items.length) list.insertAdjacentHTML("beforeend", items.map(structureHistoryRow).join(""));
        bindStructureHistoryLinks(list);
        const total = Number(data?.page?.total ?? offset + items.length);
        const nextOffset = offset + items.length;
        const count = document.querySelector("#structure-history-count");
        if (count) count.textContent = String(total);
        const pagination = document.querySelector("#structure-history-pagination");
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

  return { sessionStructureDialogs, bindSessionStructure, sessionStructureOperationsPanel, bindSessionStructureOperationsPagination };
}
