/**
 * Vue et interactions de recherche plein texte.
 *
 * Les dépendances runtime sont injectées par app.js afin de garder ce module
 * indépendant du boot de l'application et simple à tester/extraire davantage.
 */
export function createSearchFeature({
  api,
  esc,
  empty,
  render,
  fmtDate,
  relativeTimestamp,
  iconAction,
  speechItem,
}) {

async function renderSearch() {
  const q = new URLSearchParams(location.search).get("q") || "";
  const data = q ? await api.search(q, 100) : { items: [] };
  return `
    <div class="page-head"><div><h1>Recherche</h1><p>Recherche plein texte telle qu’exposée par l’API actuelle. Les filtres non contractés sont volontairement absents plutôt que simulés.</p></div></div>
    <form id="search-form" class="panel"><div class="panel__body"><div class="grid search-form-grid"><div class="field"><label for="search-q">Texte</label><input class="input" id="search-q" name="q" required minlength="1" value="${esc(q)}" placeholder="Rechercher dans les conversations" /></div><div class="actions" style="align-self:end"><button class="btn" type="submit">Rechercher</button></div></div></div></form>
    ${q ? `<section class="panel" style="margin-top:1rem"><div class="panel__head"><h2>${esc(data.items?.length || 0)} résultat(s) pour « ${esc(q)} »</h2></div><div class="panel__body">${data.items?.length ? data.items.map(searchHit).join("") : empty("Aucun résultat.")}</div></section>` : ""}`;
}

function searchHit(h) {
  const target = `/sessions/${encodeURIComponent(h.session_id)}?view=segments${h.id ? `&focus_segment=${encodeURIComponent(h.id)}` : ""}`;
  return speechItem({
    variant: "search",
    className: "search-hit",
    timeHtml: `<time>${esc(relativeTimestamp(h.started_at_ms))}</time>`,
    speakerHtml: `<span class="utterance__speaker">${esc(h.speaker_display || h.speaker_cluster || h.session_speaker || "speaker inconnu")}</span>`,
    text: h.text || h.snippet || "",
    contextHtml: `<div class="speech-item__evidence meta"><a href="${esc(target)}" data-link>${esc(h.title || `Session #${h.session_id}`)}</a><span>${esc(fmtDate(h.started_at))}</span><span>${esc(h.source_kind || "")}</span></div>`,
    rowActionsHtml: iconAction({ label: "Ouvrir ce passage dans la session", iconName: "open", href: target }),
  });
}

function bindSearch() {
  document.querySelector("#search-form")?.addEventListener("submit", (e) => {
    e.preventDefault(); const q = new FormData(e.currentTarget).get("q")?.toString().trim(); if (!q) return; history.pushState({}, "", `/search?q=${encodeURIComponent(q)}`); render();
  });
}

  return {
    renderSearch,
    bindSearch,
  };
}
