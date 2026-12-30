/** Helpers de présentation purs et réutilisables. */

export function fmtDate(value, opts = {}) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("fr-FR", {
    dateStyle: opts.dateStyle || "medium",
    timeStyle: opts.timeStyle,
  }).format(date);
}

export function fmtTime(value) {
  return fmtDate(value, { dateStyle: undefined, timeStyle: "short" }).split(" ").at(-1);
}

export function fmtDuration(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return "—";
  const seconds = Math.max(0, Math.round(Number(ms) / 1000));
  if (seconds < 60) return `${seconds} s`;

  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  if (minutes < 60) {
    return remainingSeconds ? `${minutes} min ${remainingSeconds} s` : `${minutes} min`;
  }

  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return `${hours} h ${String(remainingMinutes).padStart(2, "0")}`;
}

export function relativeTimestamp(ms) {
  const totalSeconds = Math.max(0, Math.floor(Number(ms || 0) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const hh = String(hours).padStart(2, "0");
  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  return hours ? `${hh}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function absoluteUtteranceTime(sessionStartedAt, ms) {
  const base = new Date(sessionStartedAt).getTime();
  if (Number.isNaN(base)) return "";
  return new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeStyle: "medium" })
    .format(new Date(base + Number(ms || 0)));
}

export function absoluteUtteranceClock(sessionStartedAt, ms) {
  const base = new Date(sessionStartedAt).getTime();
  if (Number.isNaN(base)) return "—";
  return new Intl.DateTimeFormat("fr-FR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date(base + Number(ms || 0)));
}

export function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} o`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} Ko`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} Mo`;
}

const ORIGIN_LABELS = Object.freeze({
  live_capture: "Capture live",
  imported_audio: "Audio importé",
  imported_video: "Vidéo importée",
  technical_probe: "Diagnostic technique",
});

const STATUS_LABELS = Object.freeze({
  unknown: "Inconnu",
  confirmed: "Confirmé",
  rejected: "Rejeté",
  merged: "Fusionné",
});

export function originLabel(origin) {
  return ORIGIN_LABELS[origin] || origin || "—";
}

export function statusLabel(status) {
  return STATUS_LABELS[status] || status || "—";
}

export function formatConfidence(value) {
  return value == null ? "—" : `${Math.round(Number(value) * 100)} %`;
}

export function toLocalInput(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
