/**
 * Transcript et identité speaker dans le workspace Session.
 *
 * Cette feature encapsule la présentation du transcript, les corrections
 * speaker/segment et les mutations DOM optimistes associées. Le coordinateur
 * app.js conserve le chargement des ressources, le shell Session et les
 * invalidations SSE globales.
 */
export function createSessionTranscriptFeature({
  api,
  state,
  hasOperation,
  esc,
  fmtDate,
  fmtDuration,
  fmtTime,
  formatConfidence,
  absoluteUtteranceClock,
  absoluteUtteranceTime,
  relativeTimestamp,
  iconAction,
  icon,
  speechItem,
  CONTRACT_PATHS,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  confirmAction,
  promptText,
  refreshRouteInPlace,
  navigate,
  apiItems,
  endActivePreview,
  setSessionActionPending,
  loadAssignableSpeakerProfiles,
}) {
function transcriptTimestamp(sessionStartedAt, ms) {
  return state.timeMode === "clock" ? absoluteUtteranceClock(sessionStartedAt, ms) : relativeTimestamp(ms);
}

function sortSessionSpeakers(items) {
  return [...items].sort((a, b) => {
    const ai = a?.speaker_profile_id != null ? 0 : 1;
    const bi = b?.speaker_profile_id != null ? 0 : 1;
    if (ai !== bi) return ai - bi;
    return String(a?.display_name || a?.speaker_cluster || "").localeCompare(String(b?.display_name || b?.speaker_cluster || ""), "fr", { sensitivity: "base" });
  });
}


function sessionUsedProfileGroups(sessionSpeakers, profileById) {
  const groups = new Map();
  for (const speaker of sessionSpeakers || []) {
    if (speaker?.speaker_profile_id == null) continue;
    const profileId = Number(speaker.speaker_profile_id);
    const profile = profileById.get(profileId) || null;
    const current = groups.get(profileId) || {
      profile_id: profileId,
      display_name: profile?.display_name || speaker.display_name || `Profil #${profileId}`,
      status: profile?.status || "confirmed",
      clusters: [],
      duration_ms: 0,
      segment_count: 0,
    };
    if (speaker.speaker_cluster && !current.clusters.includes(speaker.speaker_cluster)) current.clusters.push(speaker.speaker_cluster);
    current.duration_ms += Number(speaker.duration_ms || 0);
    current.segment_count += Number(speaker.segment_count || 0);
    groups.set(profileId, current);
  }
  return [...groups.values()].sort((a, b) => {
    const durationDiff = Number(b.duration_ms || 0) - Number(a.duration_ms || 0);
    if (durationDiff) return durationDiff;
    return String(a.display_name).localeCompare(String(b.display_name), "fr", { sensitivity: "base" });
  });
}



function audioArchiveForTranscriptItem(item, archives, fallback = null) {
  const sourceKind = String(item?.source_kind || "");
  const sourceNode = item?.source_node == null ? null : String(item.source_node);
  return archives.find(archive => String(archive?.source_kind || "") === sourceKind && (sourceNode == null || String(archive?.source_node || "") === sourceNode))
    || archives.find(archive => String(archive?.source_kind || "") === sourceKind)
    || fallback;
}


function audioSeekSeconds(sessionStartedAt, utteranceMs, audioItem) {
  if (!audioItem?.started_at) return Math.max(0, Number(utteranceMs || 0) / 1000);
  const utteranceAbs = new Date(sessionStartedAt).getTime() + Number(utteranceMs || 0);
  const audioAbs = new Date(audioItem.started_at).getTime();
  if (!Number.isFinite(utteranceAbs) || !Number.isFinite(audioAbs)) return Math.max(0, Number(utteranceMs || 0) / 1000);
  return Math.max(0, (utteranceAbs - audioAbs) / 1000);
}


function transcriptRow(item, sessionStartedAt, view, sessionConfirmedProfiles = [], rematchSuggestion = null, audioItem = null) {
  const speaker = item.speaker_display || item.speaker_cluster || "Interlocuteur non identifié";
  const identified = item.speaker_profile_id != null;
  const proposed = !identified && rematchSuggestion?.status === "proposed" ? rematchSuggestion : null;
  const proposedName = proposed?.candidate_display_name || (proposed?.candidate_profile_id ? `Profil #${proposed.candidate_profile_id}` : "");
  const shownSpeaker = proposedName || speaker;
  const quickProfileButtons = sessionConfirmedProfiles.length
    ? sessionConfirmedProfiles.map(profile => {
        const current = Number(profile.id) === Number(item.speaker_profile_id);
        const name = profile.display_name || `Profil #${profile.id}`;
        return `<button class="speaker-quick-profile" type="button" data-cluster="${esc(item.speaker_cluster || "")}" data-profile-id="${esc(profile.id)}" data-profile-name="${esc(name)}" aria-current="${current ? "true" : "false"}">${current ? "✓ " : ""}${esc(name)}</button>`;
      }).join("")
    : `<span class="speaker-name-menu__empty">Aucun profil validé dans cette session</span>`;
  const proposalReject = proposed?.proposal_kind === "rematch"
    ? `<button class="speaker-reject-proposal danger-text" type="button" data-cluster="${esc(item.speaker_cluster || "")}" data-suggestion-id="${esc(proposed.id)}">Rejeter la proposition</button>`
    : "";
  const passageSegmentIds = view === "segments" ? [item.id] : (item.segment_ids || []);
  const canReassign = hasOperation("POST", "/api/v1/sessions/{session_id}/speaker-segment-reassignments") && passageSegmentIds.length;
  const canDetach = canReassign && Boolean(item.speaker_cluster);
  const directActions = item.speaker_cluster
    ? `<div class="speaker-name-menu__separator" role="separator"></div><button class="context-preview-speaker" type="button" data-cluster="${esc(item.speaker_cluster)}" data-profile-id="${esc(item.speaker_profile_id ?? "")}">Écouter un extrait speaker</button>${canReassign ? `<button class="reassign-speaker-passage" type="button" data-cluster="${esc(item.speaker_cluster)}" data-segment-ids="${esc(passageSegmentIds.join(","))}">Attribuer ce passage à une autre personne…</button>` : ""}${identified ? `<button class="context-unidentify-speaker danger-text" type="button" data-cluster="${esc(item.speaker_cluster)}" data-profile-id="${esc(item.speaker_profile_id ?? "")}">Désidentifier ${esc(item.speaker_cluster)} dans toute la session</button>` : ""}<button class="open-full-speaker-editor" type="button" data-cluster="${esc(item.speaker_cluster)}" data-profile-id="${esc(item.speaker_profile_id ?? "")}">Modifier / autre profil…</button>`
    : "";
  const speakerControl = item.speaker_cluster
    ? `<span class="speaker-identity-inline"><details class="speaker-name-menu" data-cluster="${esc(item.speaker_cluster)}" data-profile-id="${esc(item.speaker_profile_id ?? "")}" data-base-label="${esc(speaker)}"><summary class="utterance__speaker utterance__speaker-button speaker-name-trigger" title="Changer l’identité de ${esc(speaker)}" aria-label="Changer l’identité de ${esc(speaker)}"><span class="speaker-name-label${proposed ? " speaker-name-label--proposed" : ""}">${proposed ? `<em>${esc(shownSpeaker)}</em>` : esc(shownSpeaker)}</span></summary><div class="speaker-name-menu__menu"><div class="speaker-name-menu__profiles">${quickProfileButtons}</div>${proposalReject}${directActions}</div></details>${proposed ? `<span class="speaker-proposal-source" title="${esc(proposed.proposal_source || "Suggestion")}${proposed.combined_score != null ? ` · score ${formatConfidence(proposed.combined_score)}` : ""}">${esc(proposed.proposal_source || "Suggestion")}</span><button class="speaker-proposal-accept" type="button" data-proposal-kind="${esc(proposed.proposal_kind || "rematch")}" data-cluster="${esc(item.speaker_cluster)}" data-suggestion-id="${esc(proposed.id)}" data-profile-id="${esc(proposed.candidate_profile_id)}" data-profile-name="${esc(proposedName)}" title="Valider la proposition ${esc(proposedName)}" aria-label="Valider la proposition ${esc(proposedName)}">✔</button>` : ""}</span>`
    : canReassign
      ? `<button class="utterance__speaker utterance__speaker-button unresolved-speaker-trigger reassign-speaker-passage" type="button" data-cluster="" data-segment-ids="${esc(passageSegmentIds.join(","))}" title="Attribuer ce passage à une personne" aria-label="Attribuer ce passage à une personne">${esc(speaker)}</button>`
      : `<span class="utterance__speaker">${esc(speaker)}</span>`;
  const diagnosticsText = view === "segments"
    ? `segment #${esc(item.id)} · source ${esc(item.source_kind)} · cluster ${esc(item.speaker_cluster || "—")} · profil ${esc(item.speaker_profile_id ?? "—")} · méthode ${esc(item.speaker_match_method || "—")} · confiance ${esc(formatConfidence(item.speaker_confidence))} · révision ${esc(item.revision ?? "—")}`
    : `segments : ${esc((item.segment_ids || []).join(", ") || "—")} · cluster ${esc(item.speaker_cluster || "—")} · confiance ${esc(formatConfidence(item.speaker_confidence))}`;
  const transcriptKey = view === "segments" ? `segment:${item.id}` : `utterance:${item.id}`;
  const relative = relativeTimestamp(item.started_at_ms);
  const clock = absoluteUtteranceClock(sessionStartedAt, item.started_at_ms);
  const splitAction = hasOperation("POST", "/api/v1/segments/{segment_id}/split")
    ? (view === "segments"
      ? `<button class="btn small secondary split-transcript-segment" type="button" data-segment-id="${esc(item.id)}" data-segment-text="${esc(item.text)}">Deux personnes parlent ici…</button>`
      : `<a class="btn small secondary" href="${esc(`${location.pathname}?view=segments${item.segment_ids?.[0] ? `&focus_segment=${item.segment_ids[0]}` : ""}`)}" data-link>Corriger un passage multi-speaker…</a>`)
    : "";
  const audioAction = audioItem?.id
    ? iconAction({ className: "utterance-audio-jump", label: `Écouter le passage à ${transcriptTimestamp(sessionStartedAt, item.started_at_ms)}`, iconName: "play", data: { "archive-id": audioItem.id, "audio-seek": audioSeekSeconds(sessionStartedAt, item.started_at_ms, audioItem), "audio-end": audioSeekSeconds(sessionStartedAt, item.ended_at_ms || item.started_at_ms, audioItem) } })
    : iconAction({ className: "utterance-audio-jump", label: "Audio non disponible pour ce passage", iconName: "play", disabled: true });
  const detailAction = `<details class="utterance__details"><summary title="${view === "segments" ? "Détails techniques" : "Traçabilité"}" aria-label="${view === "segments" ? "Détails techniques" : "Traçabilité"}">${icon("info")}</summary><div class="utterance__diagnostics">${diagnosticsText}${splitAction ? `<div class="diagnostic-actions">${splitAction}</div>` : ""}</div></details>`;
  const rowActions = `${canDetach ? iconAction({ className: "detach-speaker-passage", label: `Désolidariser ce passage de ${item.speaker_cluster}`, iconName: "unlink", data: { cluster: item.speaker_cluster, "segment-ids": passageSegmentIds.join(",") } }) : ""}${identified ? iconAction({ className: "context-unidentify-speaker", label: `Désidentifier ${item.speaker_cluster} dans toute la session`, iconName: "userOff", variant: "danger", data: { cluster: item.speaker_cluster, "profile-id": item.speaker_profile_id ?? "" } }) : ""}`;
  const badges = view === "segments" && item.timing_approximate ? ` <span class="badge warn timing-approx">timing approx.</span>` : "";
  return speechItem({
    key: transcriptKey,
    variant: proposed ? "review" : identified ? "identified" : "unresolved",
    attributes: view === "segments" ? `data-segment-id="${esc(item.id)}"` : "",
    timeHtml: `<time class="transcript-time" data-relative="${esc(relative)}" data-clock="${esc(clock)}" title="${esc(absoluteUtteranceTime(sessionStartedAt, item.started_at_ms))}" datetime="PT${Math.floor(Number(item.started_at_ms || 0) / 1000)}S">${esc(transcriptTimestamp(sessionStartedAt, item.started_at_ms))}</time>`,
    metaActionsHtml: audioAction,
    detailsHtml: detailAction,
    speakerHtml: speakerControl,
    text: item.text,
    badgesHtml: badges,
    rowActionsHtml: rowActions,
  });
}


function identitySuggestionsPanel(suggestions) {
  return `<section class="panel identity-assist-panel">
    <div class="panel__head compact-head"><h2>Assistance identité</h2><span class="badge neutral">non autoritaire</span></div>
    <div class="panel__body compact-list">${suggestions.length ? suggestions.slice(0, 6).map(identitySuggestionRow).join("") : `<p class="muted">Aucune suggestion persistée. L’analyse LLM ne modifie jamais l’identité : toute proposition doit être confirmée manuellement.</p>`}</div>
  </section>`;
}


function identitySuggestionRow(suggestion) {
  const score = suggestion.combined_score == null ? "—" : formatConfidence(suggestion.combined_score);
  return `<article class="suggestion-row"><div><strong>${esc(suggestion.speaker_cluster || "speaker")}</strong> → ${esc(suggestion.candidate_display_name || `Profil #${suggestion.candidate_profile_id}`)}<div class="meta"><span>score ${esc(score)}</span><span>${esc(suggestion.provider_name || "LLM")}</span></div></div><button class="btn small secondary open-suggested-speaker" type="button" data-cluster="${esc(suggestion.speaker_cluster || "")}" data-profile-id="${esc(suggestion.candidate_profile_id ?? "")}">Examiner</button></article>`;
}

function updateTranscriptTimeMode(mode) {
  if (!new Set(["relative", "clock"]).has(mode)) return;
  state.timeMode = mode;
  localStorage.setItem("ambient.session.timeMode", mode);
  document.querySelectorAll(".transcript-time").forEach(node => { node.textContent = node.dataset[mode] || "—"; });
  document.querySelectorAll(".time-mode").forEach(button => button.setAttribute("aria-pressed", button.dataset.timeMode === mode ? "true" : "false"));
}


function sessionUsedProfileCard(profile) {
  const clusters = profile.clusters || [];
  const clusterLabel = `${clusters.length} speaker${clusters.length > 1 ? "s" : ""} local${clusters.length > 1 ? "ux" : ""}`;
  const profileName = profile.display_name || `Profil #${profile.profile_id}`;
  return `<article class="speaker-chipcard speaker-profile-used">
    <div class="speaker-chipcard__main"><a href="/speakers/${esc(profile.profile_id)}" data-link><strong>${esc(profileName)}</strong></a><span class="meta">${esc(clusterLabel)} · ${esc(fmtDuration(profile.duration_ms))} · ${esc(profile.segment_count)} passage(s)</span>${clusters.length ? `<details class="speaker-used-clusters"><summary>Clusters rattachés · ${clusters.map(cluster => esc(cluster)).join(" · ")}</summary></details>` : ""}</div>
    <div class="speaker-chipcard__actions">${clusters.length && hasOperation("DELETE", CONTRACT_PATHS.unidentifySessionProfile) ? iconAction({ className: "session-profile-absent", label: `${profileName} n’est pas présent dans cette session`, iconName: "userOff", variant: "danger", data: { "profile-id": profile.profile_id, "profile-name": profileName, clusters: clusters.join(",") } }) : ""}</div>
  </article>`;
}


function matchDialog(sessionId, sessionSpeakers, profiles, suggestions = []) {
  return `<dialog id="match-dialog">
    <form method="dialog" id="match-form">
      <div class="dialog__head"><h2>Identifier le speaker</h2></div>
      <div class="dialog__body">
        <input type="hidden" name="speaker_cluster" id="match-cluster" />
        <p>La décision est envoyée à l’API. L’interface ne déduit jamais une identité acoustique elle-même.</p>
        ${hasOperation("GET", "/api/v1/sessions/{session_id}/speaker-identity-suggestions") ? `<section class="identity-suggestions-box" id="match-suggestions-section"><div class="actions preview-box__head"><strong>Suggestions d’identité</strong><span class="badge neutral">à confirmer</span></div><p class="muted">Le LLM fournit uniquement des candidats et des preuves textuelles. Il ne modifie jamais l’identité.</p><div id="match-suggestions-list">${suggestions.length ? suggestions.map(matchSuggestionCard).join("") : `<span class="muted">Aucune suggestion disponible. Lance « Suggestions IA » depuis la session pour analyser le contexte.</span>`}</div></section>` : ""}
        <section class="preview-box" id="preview-section" hidden>
          <div class="actions preview-box__head"><strong>Confirmer par la voix</strong><span class="badge neutral">audio déjà capturé</span></div>
          <p class="muted">Pendant la préécoute, le backend exclut le playback du pipeline d’ingestion. Une parole réelle simultanée peut être perdue.</p>
          <div id="preview-content"><span class="muted">Recherche d’un extrait disponible…</span></div>
          <audio id="speaker-preview-audio" controls preload="none" hidden></audio>
        </section>
        <div class="choice"><label><input type="radio" name="decision" value="existing" checked /> Même personne qu’un profil existant</label><div class="field" style="margin-top:.6rem"><label for="profile-id">Profil</label><select class="select" id="profile-id" name="profile_id">${profiles.map(p => `<option value="${esc(p.id)}" data-display-name="${esc(p.display_name || `Profil #${p.id}`)}">${esc(p.display_name || `Profil #${p.id}`)} · ${esc(p.status)}</option>`).join("")}</select></div></div>
        <div class="choice"><label><input type="radio" name="decision" value="new" /> Personne différente / nouveau profil</label><div class="field" style="margin-top:.6rem"><label for="new-display-name">Nom à attribuer</label><input class="input" id="new-display-name" name="display_name" autocomplete="off" /></div></div>
        <div class="choice"><label><input type="radio" name="decision" value="unknown" /> Je ne sais pas</label><small>Aucune mutation ne sera envoyée.</small></div>
      </div>
      <div class="dialog__foot"><button class="btn danger" id="unidentify-speaker" type="button" hidden>Désidentifier</button><button class="btn secondary" id="split-speaker" type="button" hidden>Extraire ce speaker</button><span class="dialog__spacer"></span><button class="btn ghost" id="cancel-match-speaker" type="button">Annuler</button><button class="btn" id="confirm-match" value="default">Valider</button></div>
    </form>
  </dialog>`;
}


function matchSuggestionCard(suggestion) {
  const reasons = (suggestion.reasons || []).slice(0, 2).map(reason => `<li>${esc(reason)}</li>`).join("");
  const evidence = (suggestion.evidence || []).slice(0, 2).map(item => `<li>${esc(item)}</li>`).join("");
  return `<article class="match-suggestion" data-suggestion-cluster="${esc(suggestion.speaker_cluster || "")}" hidden><div><strong>${esc(suggestion.candidate_display_name || `Profil #${suggestion.candidate_profile_id}`)}</strong><div class="meta"><span>score ${esc(formatConfidence(suggestion.combined_score))}</span>${suggestion.acoustic_score == null ? "" : `<span>acoustique ${esc(formatConfidence(suggestion.acoustic_score))}</span>`}</div>${reasons ? `<ul class="evidence-list">${reasons}</ul>` : ""}${evidence ? `<details><summary>Preuves textuelles</summary><ul class="evidence-list">${evidence}</ul></details>` : ""}</div><button class="btn small secondary use-identity-suggestion" type="button" data-profile-id="${esc(suggestion.candidate_profile_id)}">Sélectionner</button></article>`;
}


async function prepareSpeakerPreview(sessionId, speakerCluster) {
  const section = document.querySelector("#preview-section");
  const content = document.querySelector("#preview-content");
  if (!section || !content) return;
  await endActivePreview({ silent: true });
  if (!hasOperation("POST", "/api/v1/sessions/{session_id}/speaker-samples/{sample_id}/preview") || !speakerCluster) {
    section.hidden = true;
    return;
  }
  section.hidden = false;
  content.innerHTML = `<span class="muted">Recherche d’un extrait disponible…</span>`;
  try {
    const data = await api.sessionSpeakerAudioSamples(sessionId, speakerCluster);
    const samples = data.items || [];
    if (!samples.length) {
      content.innerHTML = `<span class="muted">Aucun extrait de preview disponible pour ce speaker.</span>`;
      return;
    }
    content.innerHTML = `<div class="preview-controls">
      <label class="sr-only" for="preview-sample-select">Extrait audio</label>
      <select class="select compact-select" id="preview-sample-select">${samples.map((sample, index) => `<option value="${esc(sample.id)}">Extrait ${index + 1} · ${esc(fmtDuration(sample.duration_ms))}${sample.quality == null ? "" : ` · qualité ${esc(formatConfidence(sample.quality))}`}</option>`).join("")}</select>
      <button class="btn small secondary" id="start-speaker-preview" type="button">▶ Écouter</button>
      <button class="btn small ghost" id="stop-speaker-preview" type="button" hidden>■ Arrêter</button>
    </div>`;
    document.querySelector("#start-speaker-preview")?.addEventListener("click", async (event) => {
      const sampleId = Number(document.querySelector("#preview-sample-select")?.value || 0);
      if (!sampleId) return;
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await endActivePreview({ silent: true });
        const lease = await api.startAudioPreview(sessionId, sampleId);
        if (!lease?.preview_id || !String(lease.audio_url || "").startsWith("/api/v1/audio-previews/")) {
          throw new AmbientApiError("Réponse de preview invalide ou URL audio non locale.", { code: "invalid_preview_lease" });
        }
        state.activePreviewId = lease.preview_id;
        const audio = document.querySelector("#speaker-preview-audio");
        if (!audio) return;
        audio.src = lease.audio_url;
        audio.hidden = false;
        document.querySelector("#stop-speaker-preview")?.removeAttribute("hidden");
        audio.onended = () => endActivePreview({ silent: true });
        audio.onerror = () => endActivePreview({ silent: true });
        try {
          await audio.play();
        } catch (playError) {
          showToast("Préécoute prête : utilise le bouton Lecture du lecteur audio.");
        }
      } catch (err) {
        await endActivePreview({ silent: true });
        const friendly = err.code === "preview_conflict" ? "Une autre préécoute est déjà active." : err.code === "capture_coordination_unavailable" ? "La capture ne peut pas sécuriser la préécoute actuellement." : err.message;
        showToast(friendly, true);
      } finally {
        button.disabled = false;
      }
    });
    document.querySelector("#stop-speaker-preview")?.addEventListener("click", () => endActivePreview());
  } catch (err) {
    const friendly = err.code === "speaker_sample_not_found" ? "L’extrait n’est plus disponible." : err.message;
    content.innerHTML = `<span class="muted">${esc(friendly)}</span>`;
  }
}



function splitTextInHalf(text) {
  const words = String(text || "").trim().split(/\s+/).filter(Boolean);
  if (words.length < 2) return [String(text || "").trim(), ""];
  const middle = Math.ceil(words.length / 2);
  return [words.slice(0, middle).join(" "), words.slice(middle).join(" ")];
}


async function openSegmentSplitDialog(sessionId, segmentId, text) {
  if (!hasOperation("POST", "/api/v1/segments/{segment_id}/split")) return showToast("Le split intra-segment n’est pas exposé par le contrat API courant.", true);
  const profiles = await loadAssignableSpeakerProfiles();
  const options = `<option value="">Non résolu / cluster manuel</option>${profiles.map(p => `<option value="${esc(p.id)}">${esc(p.display_name || `Profil #${p.id}`)} · #${esc(p.id)}</option>`).join("")}`;
  const initial = splitTextInHalf(text);
  const dialog = document.createElement("dialog");
  dialog.className = "segment-split-dialog";
  dialog.innerHTML = `<form id="segment-split-form"><div class="dialog__head"><h2>Scinder le segment #${esc(segmentId)}</h2></div><div class="dialog__body"><div class="alert warn"><strong>Timing approximatif.</strong> Le backend répartira les timestamps proportionnellement au texte. Le segment parent restera audité mais sera masqué du transcript courant.</div><div id="segment-split-parts" class="split-parts"></div><div class="actions"><button class="btn small ghost" id="add-split-part" type="button">+ Ajouter une partie</button><span class="muted">2 à 8 parties.</span></div></div><div class="dialog__foot"><button class="btn ghost" id="cancel-segment-split" type="button">Annuler</button><button class="btn" type="submit">Scinder</button></div></form>`;
  document.body.append(dialog);
  const parts = dialog.querySelector("#segment-split-parts");
  const addPart = (value = "") => {
    if (parts.children.length >= 8) return;
    const index = parts.children.length + 1;
    const row = document.createElement("div");
    row.className = "split-part";
    row.innerHTML = `<div class="split-part__head"><strong>Partie ${index}</strong><button class="icon-btn remove-split-part" type="button" title="Retirer cette partie" aria-label="Retirer cette partie">×</button></div><div class="field"><label>Texte</label><textarea class="input split-part-text" rows="3" required>${esc(value)}</textarea></div><div class="field"><label>Speaker / profil confirmé</label><select class="select split-part-profile">${options}</select></div>`;
    parts.append(row);
    row.querySelector(".remove-split-part").addEventListener("click", () => { if (parts.children.length > 2) { row.remove(); [...parts.children].forEach((child, i) => child.querySelector("strong").textContent = `Partie ${i + 1}`); } });
  };
  addPart(initial[0]); addPart(initial[1]);
  dialog.querySelector("#add-split-part").addEventListener("click", () => addPart(""));
  dialog.querySelector("#cancel-segment-split").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { endUiInteraction("segment-split"); dialog.remove(); });
  dialog.querySelector("#segment-split-form").addEventListener("submit", async event => {
    event.preventDefault();
    const rows = [...parts.querySelectorAll(".split-part")];
    if (rows.length < 2 || rows.length > 8) return showToast("Le split doit contenir entre 2 et 8 parties.", true);
    const payloadParts = rows.map(row => {
      const part = { text: row.querySelector(".split-part-text").value.trim() };
      const profileId = Number(row.querySelector(".split-part-profile").value || 0);
      if (profileId) part.speaker_profile_id = profileId;
      return part;
    });
    if (payloadParts.some(part => !part.text)) return showToast("Chaque partie doit contenir du texte.", true);
    const submit = event.currentTarget.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      const result = await api.splitTranscriptSegment(segmentId, { parts: payloadParts });
      state.pendingInvalidations.add("transcript.changed");
      state.pendingInvalidations.add("speakers.changed");
      showToast(`Segment scindé en ${result?.child_segment_ids?.length || payloadParts.length} parties · timing approximatif.`);
      dialog.close();
      void refreshRouteInPlace({ preserveScroll: true });
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      submit.disabled = false;
    }
  });
  beginUiInteraction("segment-split");
  dialog.showModal();
}


async function openSegmentSplitHistory(sessionId) {
  const data = await api.sessionSegmentSplits(sessionId);
  const items = apiItems(data, "operations", "splits");
  const dialog = document.createElement("dialog");
  dialog.className = "segment-history-dialog";
  dialog.innerHTML = `<div class="dialog__head"><h2>Historique des splits manuels</h2></div><div class="dialog__body"><div class="operation-list">${items.length ? items.map(op => {
    const operationId = op.operation_id || op.id || "";
    const children = op.child_segment_ids || op.children || [];
    const undone = op.status === "undone" || op.undone_at;
    const canUndo = Boolean(operationId) && !undone && op.undo_available !== false;
    return `<article class="operation-row"><div><strong>Segment #${esc(op.parent_segment_id ?? "—")}</strong><div class="meta"><span class="code">${esc(operationId || "opération")}</span><span>${esc(Array.isArray(children) ? children.length : "—")} enfant(s)</span>${op.timing_approximate ? `<span class="badge warn">timing approx.</span>` : ""}</div></div><div class="actions">${canUndo ? `<button class="btn small secondary undo-segment-split" type="button" data-operation-id="${esc(operationId)}">Annuler</button>` : `<span class="muted">Annulation indisponible</span>`}</div></article>`;
  }).join("") : `<p class="muted">Aucun split manuel dans cette session.</p>`}</div></div><div class="dialog__foot"><button class="btn ghost close-segment-history" type="button">Fermer</button></div>`;
  document.body.append(dialog);
  dialog.querySelector(".close-segment-history").addEventListener("click", () => dialog.close());
  dialog.querySelectorAll(".undo-segment-split").forEach(button => button.addEventListener("click", async () => {
    if (!await confirmAction({ title: "Annuler le split", message: "Annuler ce split manuel ?", confirmLabel: "Annuler le split" })) return;
    button.disabled = true;
    try {
      await api.undoTranscriptSegmentSplit(button.dataset.operationId);
      state.pendingInvalidations.add("transcript.changed");
      state.pendingInvalidations.add("speakers.changed");
      showToast("Split manuel annulé.");
      dialog.close();
      void refreshRouteInPlace({ preserveScroll: true });
    } catch (err) {
      const friendly = err.status === 409 ? "Ce split ne peut plus être annulé car une correction ultérieure dépend de ses segments enfants." : err.message;
      showToast(`${friendly}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    }
  }));
  dialog.addEventListener("close", () => { endUiInteraction("segment-history"); dialog.remove(); });
  beginUiInteraction("segment-history");
  dialog.showModal();
}


function rematchScore(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(3) : "—";
}


async function openRematchDialog(sessionId, { recompute = true } = {}) {
  beginUiInteraction("speaker-rematch");
  try {
    if (recompute) await api.rematchSessionSpeakers(sessionId, {});
    const [data, reviewTranscript] = await Promise.all([
      api.speakerRematchSuggestions(sessionId, true),
      api.transcript(sessionId, "utterances", { limit: 500 }).catch(() => ({ items: [] })),
    ]);
    const items = apiItems(data, "suggestions");
    const utteranceByCluster = new Map();
    for (const utterance of apiItems(reviewTranscript, "utterances")) {
      const cluster = String(utterance?.speaker_cluster || "");
      if (cluster && !utteranceByCluster.has(cluster)) utteranceByCluster.set(cluster, utterance);
    }
    const sampleByCluster = new Map();
    if (hasOperation("GET", "/api/v1/sessions/{session_id}/speakers/{speaker_cluster}/samples") && hasOperation("POST", "/api/v1/sessions/{session_id}/speaker-samples/{sample_id}/preview")) {
      await Promise.all([...new Set(items.map(item => String(item?.speaker_cluster || "")).filter(Boolean))].map(async cluster => {
        try {
          const sampleData = await api.sessionSpeakerAudioSamples(sessionId, cluster);
          const sample = apiItems(sampleData, "samples").find(item => item?.id);
          if (sample) sampleByCluster.set(cluster, sample);
        } catch (err) { console.warn("[rematch-preview-sample]", cluster, err); }
      }));
    }
    const renderReviewItem = item => {
      const cluster = String(item.speaker_cluster || "");
      const sample = sampleByCluster.get(cluster);
      const utterance = utteranceByCluster.get(cluster);
      const profileName = item.candidate_display_name || `Profil #${item.candidate_profile_id}`;
      const scoreMeta = `<div class="speech-item__evidence meta"><span>acoustique ${esc(rematchScore(item.acoustic_score))}</span><span>texte ${esc(rematchScore(item.text_score))}</span><span>combiné ${esc(rematchScore(item.combined_score))}</span><span>marge ${esc(rematchScore(item.margin))}</span><span>${esc(item.observation_count)} observation(s)</span><span>${esc(item.device_count)} device(s)</span></div><audio class="rematch-preview-audio" controls preload="none" hidden></audio>`;
      const actions = `${sample ? iconAction({ className: "listen-rematch-sample", label: "Écouter l’extrait avant de décider", iconName: "play", data: { "sample-id": sample.id } }) : iconAction({ className: "listen-rematch-sample", label: "Aucun extrait audio disponible", iconName: "play", disabled: true })}${iconAction({ className: "accept-rematch", label: `Accepter ${profileName}`, iconName: "check", variant: "primary", data: { id: item.id } })}${iconAction({ className: "reject-rematch", label: `Rejeter ${profileName}`, iconName: "reject", variant: "danger", data: { id: item.id } })}`;
      return speechItem({
        variant: "review",
        className: "rematch-card",
        attributes: `data-suggestion-id="${esc(item.id)}" data-cluster="${esc(cluster)}" data-profile-id="${esc(item.candidate_profile_id)}" data-profile-name="${esc(profileName)}"`,
        timeHtml: utterance ? `<time>${esc(relativeTimestamp(utterance.started_at_ms))}</time>` : `<time>—</time>`,
        speakerHtml: `<span class="utterance__speaker"><strong>${esc(cluster || "speaker")}</strong> → <a href="/speakers/${esc(item.candidate_profile_id)}" data-link><em>${esc(profileName)}</em></a></span>`,
        text: utterance?.text || "Extrait représentatif non disponible dans le transcript courant",
        contextHtml: scoreMeta,
        rowActionsHtml: actions,
      });
    };
    const dialog = document.createElement("dialog");
    dialog.className = "rematch-dialog speech-review-dialog";
    dialog.innerHTML = `<div class="dialog__head"><h2>Réanalyser les speakers inconnus</h2></div><div class="dialog__body"><div class="alert"><strong>Propositions uniquement.</strong> Chaque proposition reprend la même présentation qu’un passage de conversation. Écoute l’extrait avant de décider. Aucune identité n’est modifiée sans acceptation humaine.</div><div class="rematch-list speech-review-list">${items.length ? items.map(renderReviewItem).join("") : `<p class="muted">Aucune proposition courante. Les speakers unresolved n’ont pas de candidat suffisamment convaincant.</p>`}</div></div><div class="dialog__foot"><button class="btn secondary rerun-rematch" type="button">Recalculer</button><button class="btn ghost close-rematch" type="button">Fermer</button></div>`;
    document.body.append(dialog);
    items.filter(item => item?.status === "proposed").forEach(applySpeakerProposalLocally);
    dialog.querySelector(".close-rematch").addEventListener("click", () => dialog.close());
    dialog.querySelector(".rerun-rematch").addEventListener("click", async buttonEvent => { const b=buttonEvent.currentTarget; b.disabled=true; dialog.close(); await openRematchDialog(sessionId, { recompute: true }); });
    dialog.querySelectorAll(".listen-rematch-sample:not(:disabled)").forEach(button => button.addEventListener("click", async () => {
      const sampleId = Number(button.dataset.sampleId || 0);
      if (!sampleId) return;
      button.disabled = true;
      try {
        await endActivePreview({ silent: true });
        const lease = await api.startAudioPreview(sessionId, sampleId);
        state.activePreviewId = lease.preview_id;
        const audio = button.closest(".rematch-card")?.querySelector(".rematch-preview-audio");
        if (!audio) return;
        audio.src = lease.audio_url;
        audio.hidden = false;
        audio.addEventListener("ended", () => void endActivePreview({ silent: true }), { once: true });
        await audio.play();
      } catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); }
      finally { button.disabled = false; }
    }));
    const decide = async (button, accept) => {
      const suggestionId = Number(button.dataset.id || 0); if (!suggestionId) return;
      button.disabled = true;
      try {
        if (accept) await api.acceptSpeakerRematchSuggestion(sessionId, suggestionId); else await api.rejectSpeakerRematchSuggestion(sessionId, suggestionId);
        const card = button.closest(".rematch-card");
        if (accept) updateSpeakerAssignmentLocally(card?.dataset.cluster || "", Number(card?.dataset.profileId || 0), card?.dataset.profileName || `Profil #${card?.dataset.profileId || ""}`);
        else clearSpeakerProposalLocally(card?.dataset.cluster || "");
        suppressLocalSpeakerInvalidations();
        card?.remove();
        showToast(accept ? "Suggestion acceptée : identité confirmée." : "Suggestion rejetée : contrainte négative mémorisée.");
      } catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled=false; }
    };
    dialog.querySelectorAll(".accept-rematch").forEach(b => b.addEventListener("click", () => decide(b, true)));
    dialog.querySelectorAll(".reject-rematch").forEach(b => b.addEventListener("click", () => decide(b, false)));
    dialog.addEventListener("close", () => { void endActivePreview({ silent: true }); endUiInteraction("speaker-rematch"); dialog.remove(); });
    dialog.showModal();
  } catch (err) {
    endUiInteraction("speaker-rematch", { flush: false });
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  }
}


async function openReassignPassageDialog(sessionId, segmentIds, sourceCluster = "") {
  const ids = [...new Set((segmentIds || []).map(Number).filter(Number.isInteger))];
  if (!ids.length) return;
  beginUiInteraction("speaker-segment-reassignment");
  try {
    const profiles = (await loadAssignableSpeakerProfiles()).filter(profile => profile?.status === "confirmed");
    const hasSourceCluster = Boolean(sourceCluster);
    const title = hasSourceCluster ? "Ce passage est une autre personne" : "Attribuer un interlocuteur à ce passage";
    const subtitle = hasSourceCluster
      ? `${ids.length} segment(s) seront détachés de ${sourceCluster} uniquement.`
      : `${ids.length} segment(s) sans speaker identifié seront rattachés au profil choisi.`;
    const unresolvedOption = hasSourceCluster ? `<option value="unresolved">Interlocuteur non identifié (nouveau cluster local)</option>` : "";
    const emptyOption = !hasSourceCluster && !profiles.length ? `<option value="" disabled selected>Aucun profil confirmé disponible</option>` : "";
    const dialog = document.createElement("dialog");
    dialog.className = "reassign-dialog";
    dialog.innerHTML = `<form id="speaker-segment-reassignment-form"><div class="dialog__head"><div><h2>${esc(title)}</h2><p class="muted">${esc(subtitle)}</p></div></div><div class="dialog__body"><div class="alert"><strong>Correction ciblée.</strong> ${hasSourceCluster ? "Les autres passages du speaker actuel ne seront pas modifiés." : "Seuls les segments de ce passage seront modifiés."} L’opération est auditée et annulable tant que le backend la considère sûre.</div><div class="field"><label for="reassignment-target">${hasSourceCluster ? "Nouvel interlocuteur" : "Interlocuteur"}</label><select class="select" id="reassignment-target" name="target">${unresolvedOption}${emptyOption}${profiles.map(profile => `<option value="profile:${esc(profile.id)}">${esc(profile.display_name || `Profil #${profile.id}`)}</option>`).join("")}</select></div></div><div class="dialog__foot"><button class="btn ghost cancel-reassignment" type="button">Annuler</button><button class="btn" type="submit"${!hasSourceCluster && !profiles.length ? " disabled" : ""}>${hasSourceCluster ? "Réaffecter ce passage" : "Attribuer ce passage"}</button></div></form>`;
    document.body.append(dialog);
    dialog.querySelector(".cancel-reassignment")?.addEventListener("click", () => dialog.close());
    dialog.querySelector("#speaker-segment-reassignment-form")?.addEventListener("submit", async event => {
      event.preventDefault();
      const submit = event.currentTarget.querySelector('button[type="submit"]');
      const value = new FormData(event.currentTarget).get("target") || (hasSourceCluster ? "unresolved" : "");
      const profileId = String(value).startsWith("profile:") ? Number(String(value).slice(8)) : null;
      if (!hasSourceCluster && !profileId) return showToast("Choisis un profil confirmé.", true);
      if (submit) submit.disabled = true;
      try {
        const result = await api.reassignSpeakerSegments(sessionId, { segment_ids: ids, target_speaker_cluster: null, target_profile_id: profileId || null });
        suppressLocalSpeakerInvalidations(2200);
        state.pendingInvalidations.add("transcript.changed");
        state.pendingInvalidations.add("speakers.changed");
        showToast(`Passage réaffecté vers ${profileId ? "le profil choisi" : result.target_speaker_cluster || "un nouveau speaker local"}.`);
        dialog.close();
        void refreshRouteInPlace();
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        if (submit) submit.disabled = false;
      }
    });
    dialog.addEventListener("close", () => { dialog.remove(); endUiInteraction("speaker-segment-reassignment", { flush: false }); }, { once: true });
    dialog.showModal();
  } catch (err) {
    endUiInteraction("speaker-segment-reassignment", { flush: false });
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  }
}


function closeSpeakerNameMenus(cluster = "") {
  document.querySelectorAll(".speaker-name-menu[open]").forEach(menu => {
    if (!cluster || menu.dataset.cluster === cluster) menu.open = false;
  });
}


function suppressLocalSpeakerInvalidations(ms = 1800) {
  state.sessionMutationSuppressUntil = Math.max(state.sessionMutationSuppressUntil, Date.now() + ms);
  state.pendingInvalidations.delete("speakers.changed");
  state.pendingInvalidations.delete("transcript.changed");
}


function ensureQuickProfileOption(profileId, displayName) {
  if (!profileId) return;
  document.querySelectorAll(".speaker-name-menu__profiles").forEach(container => {
    if (container.querySelector(`[data-profile-id="${profileId}"]`)) return;
    container.querySelector(".speaker-name-menu__empty")?.remove();
    const button = document.createElement("button");
    button.className = "speaker-quick-profile";
    button.type = "button";
    button.dataset.profileId = String(profileId);
    button.dataset.profileName = displayName;
    button.dataset.cluster = container.closest(".speaker-name-menu")?.dataset.cluster || "";
    button.setAttribute("aria-current", "false");
    button.textContent = displayName;
    container.append(button);
  });
}


function updateSpeakerAssignmentLocally(cluster, profileId, displayName) {
  if (!cluster || !profileId) return;
  ensureQuickProfileOption(profileId, displayName);
  document.querySelectorAll(".speaker-name-menu").forEach(menu => {
    if (menu.dataset.cluster !== cluster) return;
    menu.dataset.profileId = String(profileId);
    menu.dataset.baseLabel = displayName;
    const label = menu.querySelector(".speaker-name-label");
    if (label) {
      label.classList.remove("speaker-name-label--proposed");
      label.textContent = displayName;
    }
    menu.querySelectorAll(".speaker-quick-profile").forEach(button => {
      const current = Number(button.dataset.profileId || 0) === Number(profileId);
      button.setAttribute("aria-current", current ? "true" : "false");
      button.textContent = `${current ? "✓ " : ""}${button.dataset.profileName || button.textContent.replace(/^✓\s*/, "")}`;
    });
    menu.querySelector(".speaker-reject-proposal")?.remove();
    const editor = menu.querySelector(".open-full-speaker-editor");
    if (editor) editor.dataset.profileId = String(profileId);
    menu.open = false;
    const inline = menu.closest(".speaker-identity-inline");
    inline?.querySelector(".speaker-proposal-accept")?.remove();
  });
  document.querySelectorAll(".speaker-context button").forEach(button => {
    if (button.dataset.cluster !== cluster) return;
    button.dataset.profileId = String(profileId);
    if (button.classList.contains("context-identify-speaker")) button.textContent = "Modifier l’identité";
    if (button.classList.contains("context-unidentify-speaker")) button.hidden = false;
  });
  document.querySelectorAll(".speaker-chipcard").forEach(card => {
    const button = card.querySelector(".match-speaker");
    if (button?.dataset.cluster !== cluster) return;
    const title = card.querySelector(".speaker-chipcard__main strong");
    if (title) title.textContent = displayName;
    button.dataset.profileId = String(profileId);
    button.textContent = "Modifier";
  });
}


function updateSpeakerUnidentifiedLocally(cluster) {
  if (!cluster) return;
  document.querySelectorAll(".speaker-name-menu").forEach(menu => {
    if (menu.dataset.cluster !== cluster) return;
    menu.dataset.profileId = "";
    menu.dataset.baseLabel = cluster;
    const label = menu.querySelector(".speaker-name-label");
    if (label) {
      label.classList.remove("speaker-name-label--proposed");
      label.textContent = cluster;
    }
    menu.querySelectorAll(".speaker-quick-profile").forEach(button => {
      button.setAttribute("aria-current", "false");
      button.textContent = button.dataset.profileName || button.textContent.replace(/^✓\s*/, "");
    });
    menu.querySelector(".speaker-reject-proposal")?.remove();
    const editor = menu.querySelector(".open-full-speaker-editor");
    if (editor) editor.dataset.profileId = "";
    menu.closest(".speaker-identity-inline")?.querySelector(".speaker-proposal-accept")?.remove();
    menu.open = false;
  });
  document.querySelectorAll(".speaker-context button").forEach(button => {
    if (button.dataset.cluster !== cluster) return;
    button.dataset.profileId = "";
    if (button.classList.contains("context-identify-speaker")) button.textContent = "Identifier";
    if (button.classList.contains("context-unidentify-speaker")) button.hidden = true;
  });
  document.querySelectorAll(".speaker-chipcard").forEach(card => {
    const button = card.querySelector(".match-speaker");
    if (button?.dataset.cluster !== cluster) return;
    const title = card.querySelector(".speaker-chipcard__main strong");
    if (title) title.textContent = cluster;
    button.dataset.profileId = "";
    button.textContent = "Identifier";
  });
}


function clearSpeakerProposalLocally(cluster) {
  document.querySelectorAll(".speaker-name-menu").forEach(menu => {
    if (menu.dataset.cluster !== cluster) return;
    const label = menu.querySelector(".speaker-name-label");
    if (label) {
      label.classList.remove("speaker-name-label--proposed");
      label.textContent = menu.dataset.baseLabel || cluster;
    }
    menu.querySelector(".speaker-reject-proposal")?.remove();
    menu.closest(".speaker-identity-inline")?.querySelector(".speaker-proposal-accept")?.remove();
    menu.open = false;
  });
}


function applySpeakerProposalLocally(suggestion) {
  if (!suggestion?.id || !suggestion?.speaker_cluster || !suggestion?.candidate_profile_id) return;
  const cluster = String(suggestion.speaker_cluster);
  const displayName = suggestion.candidate_display_name || `Profil #${suggestion.candidate_profile_id}`;
  document.querySelectorAll(".speaker-name-menu").forEach(menu => {
    if (menu.dataset.cluster !== cluster || Number(menu.dataset.profileId || 0)) return;
    const label = menu.querySelector(".speaker-name-label");
    if (label) {
      label.classList.add("speaker-name-label--proposed");
      label.innerHTML = `<em>${esc(displayName)}</em>`;
    }
    const menuBody = menu.querySelector(".speaker-name-menu__menu");
    if (menuBody && !menuBody.querySelector(".speaker-reject-proposal")) {
      const reject = document.createElement("button");
      reject.className = "speaker-reject-proposal danger-text";
      reject.type = "button";
      reject.dataset.cluster = cluster;
      reject.dataset.suggestionId = String(suggestion.id);
      reject.textContent = "Rejeter la proposition";
      menuBody.querySelector(".open-full-speaker-editor")?.before(reject);
    }
    const inline = menu.closest(".speaker-identity-inline");
    if (inline && !inline.querySelector(".speaker-proposal-accept")) {
      const accept = document.createElement("button");
      accept.className = "speaker-proposal-accept";
      accept.type = "button";
      accept.dataset.cluster = cluster;
      accept.dataset.suggestionId = String(suggestion.id);
      accept.dataset.profileId = String(suggestion.candidate_profile_id);
      accept.dataset.profileName = displayName;
      accept.title = `Valider la proposition ${displayName}`;
      accept.setAttribute("aria-label", `Valider la proposition ${displayName}`);
      accept.textContent = "✔";
      inline.append(accept);
    }
  });
}


function activateSessionTab(tabId, { reveal = true } = {}) {
  const available = [...document.querySelectorAll("[data-session-tab]")].map(button => button.dataset.sessionTab);
  if (!available.includes(tabId)) return;
  state.sessionAsideTab = tabId;
  localStorage.setItem("ambient.session.asideTab", tabId);
  if (reveal && state.sessionAsideCollapsed) {
    state.sessionAsideCollapsed = false;
    localStorage.setItem("ambient.session.asideCollapsed", "0");
    document.querySelector(".session-layout")?.classList.remove("session-layout--aside-collapsed");
    const toggle = document.querySelector("#toggle-session-aside");
    if (toggle) { toggle.setAttribute("aria-expanded", "true"); toggle.textContent = "⇥"; }
  }
  document.querySelectorAll("[data-session-tab]").forEach(button => button.setAttribute("aria-pressed", button.dataset.sessionTab === tabId ? "true" : "false"));
  document.querySelectorAll("[data-session-tab-target]").forEach(button => button.setAttribute("aria-pressed", button.dataset.sessionTabTarget === tabId ? "true" : "false"));
  document.querySelectorAll("[data-session-tab-panel]").forEach(panel => { panel.hidden = panel.dataset.sessionTabPanel !== tabId; });
}


async function openSessionCorrectionsHistory(sessionId) {
  beginUiInteraction("session-corrections");
  try {
    const [splitsData, speakersData, reassignmentsData] = await Promise.all([
      hasOperation("GET", "/api/v1/sessions/{session_id}/segment-splits") ? api.sessionSegmentSplits(sessionId) : Promise.resolve({ items: [] }),
      api.sessionSpeakers(sessionId),
      hasOperation("GET", "/api/v1/sessions/{session_id}/speaker-segment-reassignments") ? api.speakerSegmentReassignments(sessionId, 100) : Promise.resolve({ items: [] }),
    ]);
    const splits = apiItems(splitsData, "operations", "splits");
    const reassignments = apiItems(reassignmentsData, "operations", "reassignments");
    const profileIds = [...new Set(apiItems(speakersData, "speakers").map(item => Number(item?.speaker_profile_id || 0)).filter(Boolean))];
    const operationResults = hasOperation("GET", "/api/v1/speaker-operations")
      ? await Promise.all(profileIds.map(profileId => api.speakerOperations({ profile_id: profileId, limit: 100 }).catch(() => ({ items: [] }))))
      : [];
    const operationsById = new Map();
    for (const result of operationResults) for (const op of apiItems(result, "operations")) if (op?.id) operationsById.set(String(op.id), op);
    const operations = [...operationsById.values()].sort((a,b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
    const dialog = document.createElement("dialog");
    dialog.className = "corrections-dialog";
    dialog.innerHTML = `<div class="dialog__head"><div><h2>Historique des corrections</h2><p class="muted">Session #${esc(sessionId)} · splits de segments et opérations speaker liées aux profils visibles.</p></div></div><div class="dialog__body correction-history"><section><h3>Segments multi-speaker</h3>${splits.length ? splits.map(op => `<article class="operation-row"><div><strong>Split ${esc(op.operation_id || op.id || "")}</strong><div class="meta"><span>segment parent #${esc(op.parent_segment_id || "—")}</span><span>${esc(fmtDate(op.created_at, { timeStyle: "short" }))}</span>${op.timing_approximate ? `<span>timing approx.</span>` : ""}</div></div>${op.undo_available !== false ? `<button class="btn small secondary undo-session-segment-split" type="button" data-operation-id="${esc(op.operation_id || op.id || "")}">Annuler</button>` : `<span class="muted">Undo indisponible</span>`}</article>`).join("") : `<p class="muted">Aucun split manuel.</p>`}</section><section><h3>Réaffectations ciblées</h3>${reassignments.length ? reassignments.map(op => `<article class="operation-row"><div><strong>${esc(op.source_speaker_cluster || "—")} → ${esc(op.target_speaker_cluster || "—")}</strong><div class="meta"><span>${esc((op.segment_ids || []).length)} segment(s)</span><span>${esc(fmtDate(op.created_at, { timeStyle: "short" }))}</span><span>${esc(op.status || "active")}</span></div></div>${op.undo_available ? `<button class="btn small secondary undo-speaker-segment-reassignment" type="button" data-operation-id="${esc(op.operation_id || op.id || "")}">Annuler</button>` : `<span class="muted">Undo indisponible</span>`}</article>`).join("") : `<p class="muted">Aucune réaffectation ciblée.</p>`}</section><section><h3>Profils / speakers</h3>${operations.length ? operations.map(op => `<article class="operation-row"><div><strong>${esc(op.operation_type || "opération")} · ${esc(op.id)}</strong><div class="meta"><span>${esc(fmtDate(op.created_at, { timeStyle: "short" }))}</span><span>${esc(op.status || "—")}</span></div></div>${op.undo_available ? `<button class="btn small secondary undo-session-speaker-operation" type="button" data-operation-id="${esc(op.id)}">Annuler</button>` : `<span class="muted">Undo indisponible</span>`}</article>`).join("") : `<p class="muted">Aucune opération speaker liée aux profils visibles.</p>`}</section></div><div class="dialog__foot"><a class="btn ghost" href="/speaker-operations" data-link>Historique global</a><button class="btn" id="close-corrections-dialog" type="button">Fermer</button></div>`;
    document.body.append(dialog);
    dialog.querySelector("#close-corrections-dialog")?.addEventListener("click", () => dialog.close());
    dialog.querySelectorAll("a[data-link]").forEach(link => link.addEventListener("click", event => { event.preventDefault(); dialog.close(); navigate(link.getAttribute("href")); }));
    dialog.querySelectorAll(".undo-session-segment-split").forEach(button => button.addEventListener("click", async () => {
      const operationId = button.dataset.operationId || "";
      if (!operationId || !await confirmAction({ title: "Annuler le split", message: "Annuler cette correction multi-speaker ?", confirmLabel: "Annuler le split" })) return;
      button.disabled = true;
      try { await api.undoTranscriptSegmentSplit(operationId); button.closest(".operation-row")?.remove(); showToast("Split annulé."); state.pendingInvalidations.add("transcript.changed"); }
      catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled = false; }
    }));
    dialog.querySelectorAll(".undo-speaker-segment-reassignment").forEach(button => button.addEventListener("click", async () => {
      const operationId = button.dataset.operationId || "";
      if (!operationId || !await confirmAction({ title: "Annuler la réaffectation", message: "Restaurer le speaker précédent pour les segments concernés ?", confirmLabel: "Annuler la réaffectation" })) return;
      button.disabled = true;
      try { await api.undoSpeakerSegmentReassignment(operationId); button.closest(".operation-row")?.remove(); showToast("Réaffectation annulée."); state.pendingInvalidations.add("transcript.changed"); state.pendingInvalidations.add("speakers.changed"); }
      catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled = false; }
    }));
    dialog.querySelectorAll(".undo-session-speaker-operation").forEach(button => button.addEventListener("click", async () => {
      const operationId = button.dataset.operationId || "";
      if (!operationId || !await confirmAction({ title: "Annuler la correction speaker", message: "Annuler cette opération si le backend la considère encore sûre ?", confirmLabel: "Annuler l’opération" })) return;
      button.disabled = true;
      try { await api.undoSpeakerOperation(operationId); button.closest(".operation-row")?.remove(); showToast("Opération speaker annulée."); state.pendingInvalidations.add("speakers.changed"); }
      catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled = false; }
    }));
    dialog.addEventListener("close", () => { dialog.remove(); endUiInteraction("session-corrections"); });
    dialog.showModal();
  } catch (err) {
    endUiInteraction("session-corrections", { flush: false });
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  }
}

async function downloadRawTranscriptMarkdown(sessionId, timestamps, button) {
  beginUiInteraction("raw-transcript-export");
  if (button) {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  try {
    const result = await api.downloadRawTranscriptMarkdown(sessionId, timestamps);
    const href = URL.createObjectURL(result.blob);
    const link = document.createElement("a");
    link.href = href;
    link.download = result.filename || `session-${sessionId}-transcript.md`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(href), 0);
    showToast(`Transcript exporté en Markdown${timestamps ? " avec timestamps" : " sans timestamps"}.`);
  } catch (err) {
    const friendly = err.code === "empty_transcript"
      ? "Le transcript est vide : rien à exporter."
      : err.code === "session_not_found"
        ? "Cette session n’existe plus."
        : err.code === "invalid_query"
          ? "Les options d’export sont invalides."
          : err.message;
    showToast(`${friendly}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  } finally {
    if (button) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
    endUiInteraction("raw-transcript-export", { flush: false });
  }
}

function bindSessionTranscript(id, pagingContext = {}) {
  const mainNode = document.querySelector("#main");
  mainNode?.addEventListener("click", event => {
    const trigger = event.target.closest?.(".speaker-name-trigger");
    if (trigger) {
      const current = trigger.closest(".speaker-name-menu");
      document.querySelectorAll(".speaker-name-menu[open]").forEach(menu => { if (menu !== current) menu.open = false; });
      return;
    }
    if (!event.target.closest?.(".speaker-name-menu")) closeSpeakerNameMenus();
  });
  mainNode?.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    const openMenu = document.querySelector(".speaker-name-menu[open]");
    if (!openMenu) return;
    event.preventDefault();
    openMenu.open = false;
    openMenu.querySelector("summary")?.focus();
  });
  document.querySelector("#toggle-session-aside")?.addEventListener("click", () => {
    state.sessionAsideCollapsed = !state.sessionAsideCollapsed;
    localStorage.setItem("ambient.session.asideCollapsed", state.sessionAsideCollapsed ? "1" : "0");
    const layout = document.querySelector(".session-layout");
    const button = document.querySelector("#toggle-session-aside");
    layout?.classList.toggle("session-layout--aside-collapsed", state.sessionAsideCollapsed);
    if (button) { const label = state.sessionAsideCollapsed ? "Afficher le panneau de session" : "Replier le panneau de session"; button.setAttribute("aria-expanded", state.sessionAsideCollapsed ? "false" : "true"); button.setAttribute("aria-pressed", state.sessionAsideCollapsed ? "false" : "true"); button.title = label; button.setAttribute("aria-label", label); }
  });
  document.querySelectorAll("[data-session-tab]").forEach(button => button.addEventListener("click", () => activateSessionTab(button.dataset.sessionTab || "speakers")));
  document.querySelectorAll("[data-session-tab-target]").forEach(button => button.addEventListener("click", () => activateSessionTab(button.dataset.sessionTabTarget || "speakers")));
  document.querySelectorAll(".export-transcript-markdown").forEach(button => button.addEventListener("click", event => {
    const exportMenu = event.currentTarget.closest(".transcript-export-menu");
    const timestamps = exportMenu?.querySelector("#export-transcript-timestamps")?.checked !== false;
    void downloadRawTranscriptMarkdown(id, timestamps, event.currentTarget);
  }));
  document.querySelectorAll(".detach-speaker-passage").forEach(button => button.addEventListener("click", async () => {
    const segmentIds = String(button.dataset.segmentIds || "").split(",").map(Number).filter(Boolean);
    const cluster = button.dataset.cluster || "";
    if (!segmentIds.length || !cluster) return;
    button.disabled = true;
    beginUiInteraction("speaker-segment-detach");
    try {
      const result = await api.reassignSpeakerSegments(id, { segment_ids: segmentIds, target_speaker_cluster: null, target_profile_id: null });
      suppressLocalSpeakerInvalidations(2200);
      state.pendingInvalidations.add("transcript.changed");
      state.pendingInvalidations.add("speakers.changed");
      await refreshRouteInPlace({ preserveScroll: true });
      showToast(`Passage désolidarisé de ${cluster} vers ${result.target_speaker_cluster || "un speaker local"}.`, false, result.undo_available ? {
        label: "Annuler",
        onClick: async () => {
          await api.undoSpeakerSegmentReassignment(result.operation_id);
          suppressLocalSpeakerInvalidations(1800);
          await refreshRouteInPlace({ preserveScroll: true });
          showToast("Désolidarisation annulée.");
        },
      } : null);
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      button.disabled = false;
    } finally {
      endUiInteraction("speaker-segment-detach", { flush: false });
    }
  }));
  document.querySelectorAll(".reassign-speaker-passage").forEach(button => button.addEventListener("click", () => {
    closeSpeakerNameMenus(button.dataset.cluster || "");
    const segmentIds = String(button.dataset.segmentIds || "").split(",").map(Number).filter(Boolean);
    void openReassignPassageDialog(id, segmentIds, button.dataset.cluster || "");
  }));
  document.querySelectorAll(".session-profile-absent").forEach(button => button.addEventListener("click", async () => {
    const clusters = String(button.dataset.clusters || "").split(",").map(v => v.trim()).filter(Boolean);
    const profileName = button.dataset.profileName || `Profil #${button.dataset.profileId || ""}`;
    if (!clusters.length) return;
    const confirmed = await confirmAction({ title: "Personne absente de cette session", message: `Désidentifier « ${profileName} » de toute cette session ?`, details: `${clusters.length} cluster(s) local(aux) seront désidentifiés. Le profil global est conservé et les autres sessions ne sont pas modifiées.`, confirmLabel: "Désidentifier de la session" });
    if (!confirmed) return;
    button.disabled = true;
    beginUiInteraction("session-profile-unidentify-all");
    const profileId = Number(button.dataset.profileId || 0);
    if (!profileId || !hasOperation("DELETE", CONTRACT_PATHS.unidentifySessionProfile)) {
      endUiInteraction("session-profile-unidentify-all", { flush: false });
      button.disabled = false;
      return showToast("La désidentification atomique profil/session n’est pas disponible dans le contrat chargé.", true);
    }
    try {
      const result = await api.unidentifySessionProfile(id, profileId);
      const updated = Number(result?.updated_segments || 0);
      const already = Boolean(result?.already_absent);
      showToast(already ? `${profileName} était déjà absent de cette session.` : `${profileName} désidentifié de cette session · ${updated} segment(s) mis à jour.`);
      suppressLocalSpeakerInvalidations(2400);
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    } finally {
      endUiInteraction("session-profile-unidentify-all", { flush: false });
      void refreshRouteInPlace();
    }
  }));
  document.querySelector("#session-corrections-history")?.addEventListener("click", () => openSessionCorrectionsHistory(id));
  const focusSegment = new URLSearchParams(location.search).get("focus_segment");
  if (focusSegment) requestAnimationFrame(() => document.querySelector(`[data-segment-id="${CSS.escape(focusSegment)}"]`)?.scrollIntoView({ block: "center" }));
  document.querySelectorAll(".time-mode").forEach(button => button.addEventListener("click", () => updateTranscriptTimeMode(button.dataset.timeMode)));
  document.querySelectorAll(".split-transcript-segment").forEach(button => button.addEventListener("click", () => openSegmentSplitDialog(id, Number(button.dataset.segmentId || 0), button.dataset.segmentText || "")));
  document.querySelector("#segment-split-history")?.addEventListener("click", () => openSegmentSplitHistory(id));
  document.querySelector("#rematch-speakers")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    setSessionActionPending(button, true, "Analyse des speakers en cours…");
    try { await openRematchDialog(id, { recompute: true }); }
    finally { setSessionActionPending(button, false, "Réanalyser les inconnus"); }
  });

  document.querySelector("#reconcile-speakers")?.addEventListener("click", async (e) => {
    const button = e.currentTarget;
    if (button.disabled) return;
    beginUiInteraction("session-reconcile");
    setSessionActionPending(button, true, "Regroupement des locuteurs en cours…");
    try {
      await api.reconcileSpeakers(id);
      state.pendingInvalidations.add("speakers.changed");
      state.pendingInvalidations.add("transcript.changed");
      showToast("Réconciliation terminée.");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      setSessionActionPending(button, false, "Regrouper les locuteurs");
      endUiInteraction("session-reconcile");
    }
  });

  const matchDialogElement = document.querySelector("#match-dialog");
  matchDialogElement?.addEventListener("close", () => {
    endActivePreview({ silent: true });
    endUiInteraction("speaker-dialog");
  });
  document.querySelector("#cancel-match-speaker")?.addEventListener("click", () => matchDialogElement?.close());

  const openMatchDialog = async (cluster, profileId = 0) => {
    if (!cluster) return;
    const profileSelect = document.querySelector("#profile-id");
    if (profileSelect) {
      try {
        const profiles = await loadAssignableSpeakerProfiles();
        const current = String(profileSelect.value || profileId || "");
        profileSelect.innerHTML = profiles.map(profile => `<option value="${esc(profile.id)}">${esc(profile.display_name || `Profil #${profile.id}`)} · #${esc(profile.id)}</option>`).join("");
        if (current && profileSelect.querySelector(`option[value="${CSS.escape(current)}"]`)) profileSelect.value = current;
      } catch (err) {
        console.warn("[speaker-profiles-lazy]", err);
      }
    }
    const clusterInput = document.querySelector("#match-cluster");
    if (clusterInput) clusterInput.value = cluster;
    const unidentifyButton = document.querySelector("#unidentify-speaker");
    const splitButton = document.querySelector("#split-speaker");
    if (unidentifyButton) {
      unidentifyButton.hidden = !(profileId && hasOperation("DELETE", "/api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}"));
      unidentifyButton.dataset.cluster = cluster;
      unidentifyButton.dataset.profileId = profileId ? String(profileId) : "";
    }
    if (splitButton) {
      splitButton.hidden = !(profileId && hasOperation("POST", "/api/v1/speakers/{profile_id}/split"));
      splitButton.dataset.cluster = cluster;
      splitButton.dataset.profileId = profileId ? String(profileId) : "";
    }
    if (profileId && profileSelect?.querySelector(`option[value="${profileId}"]`)) {
      const existing = document.querySelector('input[name="decision"][value="existing"]');
      if (existing) existing.checked = true;
      profileSelect.value = String(profileId);
    }
    let visibleSuggestions = 0;
    document.querySelectorAll(".match-suggestion").forEach(row => {
      row.hidden = row.dataset.suggestionCluster !== cluster;
      if (!row.hidden) visibleSuggestions += 1;
    });
    const suggestionSection = document.querySelector("#match-suggestions-section");
    if (suggestionSection) suggestionSection.dataset.visibleCount = String(visibleSuggestions);
    beginUiInteraction("speaker-dialog");
    matchDialogElement?.showModal();
    prepareSpeakerPreview(id, cluster);
  };

  const bindAppendedTranscriptRows = root => {
    root.querySelectorAll?.(".match-speaker").forEach(btn => btn.addEventListener("click", () => void openMatchDialog(btn.dataset.cluster || "", Number(btn.dataset.profileId || 0))));
    root.querySelectorAll?.(".open-full-speaker-editor").forEach(btn => btn.addEventListener("click", () => void openMatchDialog(btn.dataset.cluster || "", Number(btn.dataset.profileId || 0))));
    root.querySelectorAll?.(".split-transcript-segment").forEach(button => button.addEventListener("click", () => openSegmentSplitDialog(id, Number(button.dataset.segmentId || 0), button.dataset.segmentText || "")));
    root.querySelectorAll?.(".detach-speaker-passage").forEach(button => button.addEventListener("click", async () => {
      const segmentIds = String(button.dataset.segmentIds || "").split(",").map(Number).filter(Boolean);
      const cluster = button.dataset.cluster || "";
      if (!segmentIds.length || !cluster) return;
      button.disabled = true;
      beginUiInteraction("speaker-segment-detach");
      try {
        const result = await api.reassignSpeakerSegments(id, { segment_ids: segmentIds, target_speaker_cluster: null, target_profile_id: null });
        suppressLocalSpeakerInvalidations(2200);
        state.pendingInvalidations.add("transcript.changed");
        state.pendingInvalidations.add("speakers.changed");
        await refreshRouteInPlace({ preserveScroll: true });
        showToast(`Passage désolidarisé de ${cluster} vers ${result.target_speaker_cluster || "un speaker local"}.`);
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        button.disabled = false;
      } finally {
        endUiInteraction("speaker-segment-detach", { flush: false });
      }
    }));
    root.querySelectorAll?.(".reassign-speaker-passage").forEach(button => button.addEventListener("click", () => {
      closeSpeakerNameMenus(button.dataset.cluster || "");
      const segmentIds = String(button.dataset.segmentIds || "").split(",").map(Number).filter(Boolean);
      void openReassignPassageDialog(id, segmentIds, button.dataset.cluster || "");
    }));
  };

  document.querySelectorAll(".match-speaker").forEach(btn => btn.addEventListener("click", () => void openMatchDialog(btn.dataset.cluster || "", Number(btn.dataset.profileId || 0))));
  document.querySelectorAll(".open-full-speaker-editor").forEach(btn => btn.addEventListener("click", () => void openMatchDialog(btn.dataset.cluster || "", Number(btn.dataset.profileId || 0))));

  document.querySelector("#load-more-transcript")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    const cursor = button.dataset.cursor || pagingContext.page?.next_cursor || "";
    if (!cursor) return;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    const previousLabel = button.textContent;
    button.textContent = "Chargement…";
    try {
      const limit = Number(pagingContext.page?.limit || 200);
      const next = await api.transcript(id, pagingContext.view || "utterances", { limit, cursor });
      const nextItems = apiItems(next, "utterances", "segments");
      const transcriptNode = document.querySelector(".transcript");
      if (!transcriptNode) throw new Error("Conteneur transcript indisponible.");
      const proposalByCluster = pagingContext.proposalByCluster instanceof Map ? pagingContext.proposalByCluster : new Map();
      const archives = Array.isArray(pagingContext.audioArchives) ? pagingContext.audioArchives : [];
      const temp = document.createElement("div");
      temp.innerHTML = nextItems.map(item => transcriptRow(
        item,
        pagingContext.sessionStartedAt,
        pagingContext.view || "utterances",
        pagingContext.sessionConfirmedProfiles || [],
        proposalByCluster.get(String(item.speaker_cluster || "")),
        audioArchiveForTranscriptItem(item, archives, pagingContext.primaryAudio || null),
      )).join("");
      bindAppendedTranscriptRows(temp);
      pagingContext.onRowsAppended?.(temp);
      while (temp.firstChild) transcriptNode.appendChild(temp.firstChild);
      const page = next?.page || {};
      pagingContext.page = page;
      const summary = document.querySelector("#transcript-page-summary");
      if (summary) summary.textContent = `${transcriptNode.querySelectorAll("[data-transcript-key]").length} passage(s) chargé(s)`;
      if (page.has_more && page.next_cursor) {
        button.dataset.cursor = page.next_cursor;
        button.disabled = false;
        button.removeAttribute("aria-busy");
        button.textContent = previousLabel || "Charger la suite";
      } else {
        document.querySelector("#transcript-pagination")?.setAttribute("hidden", "");
      }
    } catch (err) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = previousLabel || "Charger la suite";
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    }
  });

  document.querySelector(".transcript-panel")?.addEventListener("click", async event => {
    const quick = event.target.closest?.(".speaker-quick-profile");
    if (quick) {
      event.preventDefault();
      const cluster = quick.dataset.cluster || quick.closest(".speaker-name-menu")?.dataset.cluster || "";
      const profileId = Number(quick.dataset.profileId || 0);
      const displayName = quick.dataset.profileName || `Profil #${profileId}`;
      if (!cluster || !profileId) return;
      const currentId = Number(quick.closest(".speaker-name-menu")?.dataset.profileId || 0);
      if (currentId === profileId) { closeSpeakerNameMenus(cluster); return; }
      beginUiInteraction("speaker-quick-assign");
      quick.disabled = true;
      let success = false;
      try {
        await api.matchSpeaker(id, { speaker_cluster: cluster, profile_id: profileId });
        updateSpeakerAssignmentLocally(cluster, profileId, displayName);
        suppressLocalSpeakerInvalidations();
        showToast(`${displayName} attribué à ${cluster}.`);
        success = true;
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        quick.disabled = false;
      } finally {
        endUiInteraction("speaker-quick-assign", { flush: !success });
      }
      return;
    }

    const accept = event.target.closest?.(".speaker-proposal-accept");
    if (accept) {
      event.preventDefault();
      const cluster = accept.dataset.cluster || "";
      const suggestionId = Number(accept.dataset.suggestionId || 0);
      const profileId = Number(accept.dataset.profileId || 0);
      const displayName = accept.dataset.profileName || `Profil #${profileId}`;
      const proposalKind = accept.dataset.proposalKind || "rematch";
      if (!cluster || !profileId || (proposalKind === "rematch" && !suggestionId)) return;
      beginUiInteraction("speaker-proposal-accept");
      accept.disabled = true;
      let success = false;
      try {
        if (proposalKind === "rematch") await api.acceptSpeakerRematchSuggestion(id, suggestionId);
        else await api.matchSpeaker(id, { speaker_cluster: cluster, profile_id: profileId });
        updateSpeakerAssignmentLocally(cluster, profileId, displayName);
        suppressLocalSpeakerInvalidations();
        showToast(`Proposition ${proposalKind === "rematch" ? "de rematching" : "d’identité"} validée : ${displayName}.`);
        success = true;
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        accept.disabled = false;
      } finally {
        endUiInteraction("speaker-proposal-accept", { flush: !success });
      }
      return;
    }

    const reject = event.target.closest?.(".speaker-reject-proposal");
    if (reject) {
      event.preventDefault();
      const cluster = reject.dataset.cluster || "";
      const suggestionId = Number(reject.dataset.suggestionId || 0);
      if (!cluster || !suggestionId) return;
      beginUiInteraction("speaker-proposal-reject");
      reject.disabled = true;
      let success = false;
      try {
        await api.rejectSpeakerRematchSuggestion(id, suggestionId);
        clearSpeakerProposalLocally(cluster);
        suppressLocalSpeakerInvalidations();
        showToast(`Proposition rejetée pour ${cluster}.`);
        success = true;
      } catch (err) {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
        reject.disabled = false;
      } finally {
        endUiInteraction("speaker-proposal-reject", { flush: !success });
      }
    }
  });
  document.querySelectorAll(".context-identify-speaker, .context-preview-speaker").forEach(btn => btn.addEventListener("click", () => openMatchDialog(btn.dataset.cluster || "", Number(btn.dataset.profileId || 0))));
  document.querySelectorAll(".context-unidentify-speaker").forEach(btn => btn.addEventListener("click", async () => {
    const cluster = btn.dataset.cluster || "";
    if (!cluster || !await confirmAction({ title: "Désidentifier le speaker", message: `Désidentifier ${cluster} ?`, details: "Le profil global sera conservé.", confirmLabel: "Désidentifier", destructive: true })) return;
    beginUiInteraction("speaker-unidentify-direct");
    btn.disabled = true;
    try {
      const result = await api.unidentifySpeaker(id, cluster);
      updateSpeakerUnidentifiedLocally(cluster);
      suppressLocalSpeakerInvalidations();
      showToast(result?.already_unidentified ? `${cluster} était déjà désidentifié.` : `${cluster} a été désidentifié.`);
    } catch (err) {
      const friendly = err.code === "speaker_cluster_not_found" ? "Ce speaker n’existe plus dans la session." : err.message;
      showToast(`${friendly}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      btn.disabled = false;
    } finally {
      endUiInteraction("speaker-unidentify-direct");
    }
  }));
  document.querySelectorAll(".open-suggested-speaker").forEach(btn => btn.addEventListener("click", () => openMatchDialog(btn.dataset.cluster || "", Number(btn.dataset.profileId || 0))));
  document.querySelectorAll(".use-identity-suggestion").forEach(button => button.addEventListener("click", () => {
    const profileId = Number(button.dataset.profileId || 0);
    const profileSelect = document.querySelector("#profile-id");
    if (!profileId || !profileSelect?.querySelector(`option[value="${profileId}"]`)) return showToast("Le profil suggéré n’est plus disponible dans la liste courante.", true);
    const existing = document.querySelector('input[name="decision"][value="existing"]');
    if (existing) existing.checked = true;
    profileSelect.value = String(profileId);
    showToast("Candidat sélectionné. Valide pour confirmer l’identité.");
  }));

  document.querySelector("#generate-identity-suggestions")?.addEventListener("click", async (event) => {
    const prompt = await promptText({ title: "Suggestions d’identité", label: "Instruction supplémentaire (optionnelle)", value: "", required: false, confirmLabel: "Analyser" });
    if (prompt == null) return;
    const button = event.currentTarget;
    beginUiInteraction("identity-suggestions");
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try {
      await api.generateIdentitySuggestions(id, prompt.trim());
      state.pendingInvalidations.add("speakers.changed");
      showToast("Suggestions d’identité recalculées. Elles restent à confirmer manuellement.");
    } catch (err) {
      showToast(err.message, true);
    } finally {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      endUiInteraction("identity-suggestions");
    }
  });

  document.querySelector("#unidentify-speaker")?.addEventListener("click", async (e) => {
    const button = e.currentTarget;
    const cluster = button.dataset.cluster || "";
    if (!cluster) return;
    if (!hasOperation("DELETE", "/api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}")) return showToast("La désidentification n’est pas exposée par le contrat API courant.", true);
    if (!await confirmAction({ title: "Désidentifier le speaker", message: `Désidentifier ${cluster} ?`, details: "Le profil global sera conservé.", confirmLabel: "Désidentifier", destructive: true })) return;
    button.disabled = true;
    try {
      const result = await api.unidentifySpeaker(id, cluster);
      updateSpeakerUnidentifiedLocally(cluster);
      suppressLocalSpeakerInvalidations();
      showToast(result?.already_unidentified ? `${cluster} était déjà désidentifié.` : `${cluster} a été désidentifié.`);
      matchDialogElement?.close();
    } catch (err) {
      const friendly = err.code === "speaker_cluster_not_found" ? "Ce speaker n’existe plus dans la session." : err.message;
      showToast(friendly, true);
      button.disabled = false;
    }
  });

  document.querySelector("#split-speaker")?.addEventListener("click", async (e) => {
    const button = e.currentTarget;
    const cluster = button.dataset.cluster || "";
    const profileId = Number(button.dataset.profileId || 0);
    if (!cluster || !profileId) return;
    if (!hasOperation("POST", "/api/v1/speakers/{profile_id}/split")) return showToast("L’extraction d’un speaker n’est pas exposée par le contrat API courant.", true);
    if (!await confirmAction({ title: "Extraire le speaker", message: `Extraire ${cluster} du profil #${profileId} vers un nouveau profil ?`, details: "Le profil source est conservé ; le cluster de cette session devient un nouveau profil.", confirmLabel: "Extraire" })) return;
    const displayName = await promptText({ title: "Nouveau profil", label: "Nom du nouveau profil (optionnel)", value: "", required: false, confirmLabel: "Continuer" });
    if (displayName == null) return;
    button.disabled = true;
    try {
      const payload = { session_id: id, speaker_cluster: cluster };
      if (displayName.trim()) payload.display_name = displayName.trim();
      const result = await api.splitSpeaker(profileId, payload);
      state.pendingInvalidations.add("speakers.changed");
      state.pendingInvalidations.add("transcript.changed");
      showToast(`Speaker extrait vers le profil #${result.new_profile_id}.`);
      matchDialogElement?.close();
    } catch (err) {
      const friendly = err.code === "speaker_cluster_not_found" ? "Ce speaker n’existe plus dans la session." : err.message;
      showToast(friendly, true);
      button.disabled = false;
    }
  });

  document.querySelector("#match-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const decision = fd.get("decision");
    if (decision === "unknown") { matchDialogElement?.close(); return; }
    const cluster = fd.get("speaker_cluster")?.toString();
    let payload;
    if (decision === "existing") {
      const profileId = Number(fd.get("profile_id"));
      if (!profileId) return showToast("Choisis un profil existant.", true);
      payload = { speaker_cluster: cluster, profile_id: profileId };
    } else {
      const displayName = fd.get("display_name")?.toString().trim();
      if (!displayName) return showToast("Le nom du nouveau profil est requis.", true);
      payload = { speaker_cluster: cluster, profile_id: null, display_name: displayName };
    }
    const submit = document.querySelector("#confirm-match");
    if (submit) submit.disabled = true;
    try {
      const result = await api.matchSpeaker(id, payload);
      const profileId = Number(result?.speaker_profile_id || payload.profile_id || 0);
      let displayName = payload.display_name || "";
      if (decision === "existing") {
        const option = document.querySelector(`#profile-id option[value="${profileId}"]`);
        displayName = option?.dataset.displayName || option?.textContent?.split(" · ")[0] || `Profil #${profileId}`;
      }
      if (profileId) updateSpeakerAssignmentLocally(cluster, profileId, displayName || `Profil #${profileId}`);
      suppressLocalSpeakerInvalidations();
      showToast("Identité confirmée.");
      matchDialogElement?.close();
    } catch (err) {
      showToast(err.message, true);
      if (submit) submit.disabled = false;
    }
  });

}

  return {
    sortSessionSpeakers,
    sessionUsedProfileGroups,
    audioArchiveForTranscriptItem,
    transcriptRow,
    sessionUsedProfileCard,
    matchDialog,
    bindSessionTranscript,
  };
}
