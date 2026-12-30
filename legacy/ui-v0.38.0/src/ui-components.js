const esc = (value) => String(value ?? "")
  .replaceAll("&", "&amp;")
  .replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;")
  .replaceAll("'", "&#039;");

const ICONS = Object.freeze({
  play: '<path d="M8 5v14l11-7z"/>',
  pause: '<path d="M7 5h4v14H7zm6 0h4v14h-4z"/>',
  rename: '<path d="M4 17.25V21h3.75L18.81 9.94l-3.75-3.75L4 17.25zm16.71-10.04a1 1 0 0 0 0-1.42l-2.5-2.5a1 1 0 0 0-1.42 0l-1.96 1.96 3.75 3.75 2.13-1.79z"/>',
  delete: '<path d="M6 7h12l-1 14H7L6 7zm3-4h6l1 2h4v2H4V5h4l1-2z"/>',
  reconcile: '<path d="M7 7h7V4l5 4-5 4V9H7a3 3 0 0 0-3 3H2a5 5 0 0 1 5-5zm10 10h-7v3l-5-4 5-4v3h7a3 3 0 0 0 3-3h2a5 5 0 0 1-5 5z"/>',
  rematch: '<path d="M12 3a9 9 0 1 0 8.49 6H18.4A7 7 0 1 1 12 5c1.78 0 3.4.66 4.63 1.75L14 9h7V2l-2.94 2.94A8.94 8.94 0 0 0 12 3z"/>',
  compare: '<path d="M4 6h7v2H4V6zm9 0h7v2h-7V6zM4 11h5v2H4v-2zm7 0h9v2h-9v-2zM4 16h9v2H4v-2zm11 0h5v2h-5v-2z"/>',
  history: '<path d="M13 3a9 9 0 1 0 8.95 10h-2.02A7 7 0 1 1 18 7.05V10h-6V4l2.42 2.42A8.97 8.97 0 0 0 13 3zm-1 5h2v5l4 2-1 1.73-5-2.73V8z"/>',
  refine: '<path d="m12 2 1.55 4.45L18 8l-4.45 1.55L12 14l-1.55-4.45L6 8l4.45-1.55L12 2zm6 10 .93 2.57L21.5 15.5l-2.57.93L18 19l-.93-2.57-2.57-.93 2.57-.93L18 12zM6 13l1.24 3.26L10.5 17.5l-3.26 1.24L6 22l-1.24-3.26L1.5 17.5l3.26-1.24L6 13z"/>',
  attachment: '<path d="M16.5 6.5 9.7 13.3a2 2 0 1 0 2.83 2.83l7.08-7.08a4 4 0 0 0-5.66-5.66L6.87 10.46a6 6 0 1 0 8.49 8.49l6.36-6.36-1.42-1.42-6.36 6.36a4 4 0 1 1-5.66-5.66l7.08-7.08a2 2 0 1 1 2.83 2.83l-7.08 7.08-.71-.71 7.08-7.08-1.42-1.42z"/>',
  document: '<path d="M6 2h8l4 4v16H6V2zm7 2v4h4l-4-4zM8 12h8v2H8v-2zm0 4h8v2H8v-2z"/>',
  summary: '<path d="M5 4h14v2H5V4zm0 4h14v2H5V8zm0 4h9v2H5v-2zm0 4h11v2H5v-2z"/>',
  conversation: '<path d="M4 4h16v12H9l-5 4V4zm2 2v10l2.3-2H18V6H6zm2 2h8v2H8V8zm0 4h6v2H8v-2z"/>',
  batch: '<path d="M6 2h8l4 4v5h-2V8h-4V4H8v7H6V2zm6 10a5 5 0 1 1-4.58 3H5l3-3 3 3H9.55A3 3 0 1 0 12 13v-1z"/>',
  cut: '<path d="M9.64 7.64 12 10l2.36-2.36A4 4 0 1 1 16 9.27L13.41 12 16 14.73a4 4 0 1 1-1.64 1.63L12 14l-2.36 2.36A4 4 0 1 1 8 14.73L10.59 12 8 9.27a4 4 0 1 1 1.64-1.63zM6 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm12 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM6 16a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm12 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"/>',
  merge: '<path d="M5 4h4v2H7v4a3 3 0 0 0 3 3h4.17L11.6 10.4 13 9l5 5-5 5-1.4-1.4 2.6-2.6H10a5 5 0 0 1-5-5V4zm12 0h2v6a5 5 0 0 1-1.1 3.13l-1.52-1.3A3 3 0 0 0 17 10V4z"/>',
  email: '<path d="M3 5h18v14H3V5zm2 2v.4l7 4.7 7-4.7V7H5zm14 10V9.8l-7 4.7-7-4.7V17h14z"/>',
  audio: '<path d="M9 7H5v10h4l5 4V3L9 7zm8.5 5a4.5 4.5 0 0 0-2.5-4.03v8.06A4.5 4.5 0 0 0 17.5 12zm0-8v2.06A7 7 0 0 1 21 12a7 7 0 0 1-3.5 5.94V20A9 9 0 0 0 23 12a9 9 0 0 0-5.5-8z"/>',
  speakers: '<path d="M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm6-2a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM2 21v-2a6 6 0 0 1 12 0v2H2zm12.5 0v-2a7.5 7.5 0 0 0-1.12-3.94A5 5 0 0 1 22 18v3h-7.5z"/>',
  copy: '<path d="M8 8h12v14H8V8zm-4-6h12v4h-2V4H6v12h-2V2z"/>',
  download: '<path d="M11 3h2v10l3.5-3.5 1.4 1.4-5.9 5.9-5.9-5.9 1.4-1.4L11 13V3zM4 19h16v2H4v-2z"/>',
  open: '<path d="M14 3h7v7h-2V6.41l-9.3 9.3-1.4-1.42 9.29-9.29H14V3zM5 5h6v2H7v10h10v-4h2v6H5V5z"/>',
  unlink: '<path d="m8.46 15.54-1.42 1.42-2-2a5 5 0 0 1 7.07-7.07l1 1-1.42 1.42-1-1a3 3 0 0 0-4.24 4.24l2.01 1.99zm7.08-7.08 1.42-1.42 2 2a5 5 0 0 1-7.07 7.07l-1-1 1.42-1.42 1 1a3 3 0 0 0 4.24-4.24l-2.01-1.99zM4.93 3.51l15.56 15.56-1.42 1.42L3.51 4.93l1.42-1.42z"/>',
  userOff: '<path d="M9 11a4 4 0 1 0-3.1-6.53l5.63 5.63A3.98 3.98 0 0 0 9 11zm8.5 10H2v-2a7 7 0 0 1 11.87-5.02L17.5 17.6V21zM3.51 2.1 21.9 20.49l-1.41 1.41L2.1 3.51 3.51 2.1z"/>',
  info: '<path d="M11 10h2v8h-2v-8zm0-4h2v2h-2V6zm1-4a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16z"/>',
  more: '<path d="M5 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm7 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm7 0a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"/>',
  panel: '<path d="M3 4h18v16H3V4zm2 2v12h10V6H5zm12 0v12h2V6h-2z"/>',
  check: '<path d="m9.2 16.2-4.4-4.4L3.4 13.2 9.2 19 21 7.2 19.6 5.8z"/>',
  reject: '<path d="M6 5 5 6l6 6-6 6 1 1 6-6 6 6 1-1-6-6 6-6-1-1-6 6z"/>',
  close: '<path d="m6.4 5 5.6 5.6L17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4-5.6-5.6L6.4 19 5 17.6l5.6-5.6L5 6.4 6.4 5z"/>',
});

export function icon(name, { decorative = true } = {}) {
  const path = ICONS[name] || ICONS.more;
  return `<svg class="ui-icon" viewBox="0 0 24 24" ${decorative ? 'aria-hidden="true"' : 'role="img"'} focusable="false">${path}</svg>`;
}

export function iconAction({ id = "", className = "", label, iconName = "more", variant = "", data = {}, disabled = false, href = "", pressed = null, title = "" } = {}) {
  const attrs = Object.entries(data || {}).map(([key, value]) => ` data-${esc(key)}="${esc(value)}"`).join("");
  const common = `${id ? ` id="${esc(id)}"` : ""} class="icon-action ${variant ? `icon-action--${esc(variant)} ` : ""}${esc(className)}" title="${esc(title || label)}" data-tooltip="${esc(title || label)}" aria-label="${esc(label)}"${pressed == null ? "" : ` aria-pressed="${pressed ? "true" : "false"}"`}${attrs}`;
  return href
    ? `<a${common} href="${esc(href)}" data-link>${icon(iconName)}</a>`
    : `<button${common} type="button"${disabled ? " disabled" : ""}>${icon(iconName)}</button>`;
}

export function resourceIndicator({ target, iconName, count = null, label, detail = "", state = "neutral" } = {}) {
  return `<button class="resource-indicator resource-indicator--${esc(state)}" type="button" data-session-tab-target="${esc(target)}" title="${esc(detail ? `${label} · ${detail}` : label)}" aria-label="${esc(detail ? `${label}. ${detail}` : label)}">${icon(iconName)}${count == null ? "" : `<strong>${esc(count)}</strong>`}<span>${esc(label)}</span>${detail ? `<small>${esc(detail)}</small>` : ""}</button>`;
}

export function speechItem({ key = "", variant = "normal", className = "", attributes = "", timeHtml = "", metaActionsHtml = "", speakerHtml = "", text = "", badgesHtml = "", rowActionsHtml = "", detailsHtml = "", contextHtml = "" } = {}) {
  return `<article class="speech-item speech-item--${esc(variant)} utterance ${esc(className)}"${key ? ` data-transcript-key="${esc(key)}"` : ""}${attributes ? ` ${attributes}` : ""}>
    <div class="speech-item__meta utterance__meta">${timeHtml}<div class="speech-item__meta-actions utterance__meta-actions">${metaActionsHtml}${detailsHtml}</div></div>
    <div class="speech-item__content utterance__content"><p class="speech-item__line utterance__line"><span class="speech-item__speaker utterance__speaker-lead">${speakerHtml}<span class="utterance__separator"> :</span></span> <span class="speech-item__text utterance__text">${esc(text)}</span>${badgesHtml}</p>${contextHtml}</div>
    ${rowActionsHtml ? `<div class="speech-item__actions" aria-label="Actions du passage">${rowActionsHtml}</div>` : ""}
  </article>`;
}

export function documentActions(documentId, { includeOpen = true } = {}) {
  return `<div class="document-actions" role="group" aria-label="Actions du document">${includeOpen ? iconAction({ className: "open-session-document", label: "Lire le document", iconName: "open", data: { "document-id": documentId } }) : ""}${iconAction({ className: "copy-session-document", label: "Copier le Markdown", iconName: "copy", data: { "document-id": documentId } })}${iconAction({ className: "download-session-document", label: "Télécharger le Markdown", iconName: "download", data: { "document-id": documentId } })}</div>`;
}
