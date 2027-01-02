import type { components } from "./schema";

type Worker = components["schemas"]["WorkerState"];
type Admission = components["schemas"]["DoctorResponse"]["heavy_admission"];

const names = ["jobs", "capture", "archive", "providers"];
const codes = [
  "WORKER.EXIT",
  "ARCHIVE.VOLUME_UNAVAILABLE",
  "ARCHIVE.HASH_MISMATCH",
  "ARCHIVE.WRITE_FAILED",
];
const states = ["running", "retrying", "dead"];
const admission: Record<Admission, string> = {
  OK: "autorisés",
  POWER_OR_LOAD: "en attente de ressources ou du secteur",
  IDLE_UNAVAILABLE: "inactivité non mesurable",
  DESKTOP_ACTIVE: "en attente d’inactivité",
  RESOURCE_BUDGET: "budget de ressources atteint",
};

export function admissionLabel(code: Admission) {
  return Object.hasOwn(admission, code) ? admission[code] : "indisponible";
}
const numeric = (v: unknown) =>
  typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null;
const code = (v: unknown) =>
  typeof v === "string" && codes.includes(v)
    ? v
    : v == null
      ? null
      : "non reconnu";

export function safeWorkers(items: Worker[] | undefined) {
  if (!Array.isArray(items)) return null;
  return items.map((w) => ({
    worker: names.includes(w.worker) ? w.worker : "Service inconnu",
    state: states.includes(w.state) ? w.state : "inconnu",
    heartbeat: numeric(w.heartbeat),
    next_retry_at: numeric(w.next_retry_at),
    retry_count: numeric(w.retry_count),
    last_error_code: code(w.last_error_code),
  }));
}

// Only project operational metrics, including for the technical JSON and clipboard.
export function safeArchive(raw?: Record<string, unknown>) {
  if (!raw) return null;
  return {
    pending_transfers: numeric(raw.pending_transfers),
    pending_oldest_age_s: numeric(raw.pending_oldest_age_s),
    last_success_at: numeric(raw.last_success_at),
    last_error_code: code(raw.last_error_code),
    retries: numeric(raw.retries),
  };
}
export function archiveWarning(
  archive: ReturnType<typeof safeArchive>,
  mounted: boolean,
) {
  if (!archive?.pending_transfers) return "";
  if (mounted === false) return "Archivage bloqué · volume déconnecté";
  return archive.last_error_code
    ? "Transferts en attente après une erreur d’archivage"
    : "";
}
export function dateLabel(seconds: number | null) {
  return seconds !== null && seconds < 8640000000000
    ? new Date(seconds * 1000).toLocaleString("fr-FR")
    : "indisponible";
}
