// #248 : conservation des brouillons d'édition (sessionStorage), extraite
// d'App.vue. Le storage est injecté pour être testable ; la clé est par
// session pour isoler les brouillons entre sessions.

import type { Edit } from "./text";

export interface DraftFlight {
  request: Edit;
  viewVersion: number;
}

export interface DraftPayload {
  text: string;
  rev: number;
  shadow: string;
  pending: Edit | undefined;
  version: number;
  flight: DraftFlight | undefined;
}

export function draftKey(sessionId: number): string {
  return "draft-" + sessionId;
}

export function writeDraft(
  storage: Storage,
  sessionId: number,
  payload: DraftPayload,
): void {
  storage.setItem(draftKey(sessionId), JSON.stringify(payload));
}

export function readDraft(
  storage: Storage,
  sessionId: number,
): DraftPayload | undefined {
  const raw = storage.getItem(draftKey(sessionId));
  if (!raw) return undefined;
  try {
    return JSON.parse(raw) as DraftPayload;
  } catch {
    return undefined;
  }
}

export function clearDraft(storage: Storage, sessionId: number): void {
  storage.removeItem(draftKey(sessionId));
}
