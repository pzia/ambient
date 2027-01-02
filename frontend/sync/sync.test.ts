// #248 : tests unitaires de la synchronisation extraite (node --test).
// Couvrent Unicode, rébase/conflits, brouillons par session, parseur SSE,
// reconnexion et libération des abonnements — sans navigateur.

import { test } from "node:test";
import assert from "node:assert/strict";

import { applyText, diff, minimalChange, rebasePosition } from "./text.ts";
import type { Edit } from "./text.ts";
import { clearDraft, draftKey, readDraft, writeDraft } from "./draft.ts";
import type { DraftPayload } from "./draft.ts";
import { SseParser, listenEvents } from "./sse.ts";

function edit(pos: number, before: string, insert: string, oid = "o"): Edit {
  return { base: 0, oid, pos, before, insert };
}

// --- Fonctions pures du texte (Unicode compris) ---

test("diff : insertion Unicode (emoji sur points de code)", () => {
  const d = diff("abc", "ab🐦c", 3, "id1");
  assert.equal(d.pos, 2);
  assert.equal(d.before, "");
  assert.equal(d.insert, "🐦");
  assert.equal(d.base, 3);
  assert.equal(d.oid, "id1");
  assert.equal(applyText("abc", d), "ab🐦c");
});

test("diff : suppression et remplacement", () => {
  const d = diff("hello world", "hello there", 0, "x");
  assert.equal(applyText("hello world", d), "hello there");
  const del = diff("abcdef", "abef", 0, "y");
  assert.equal(applyText("abcdef", del), "abef");
});

test("applyText : lève une erreur en cas de conflit", () => {
  assert.throws(() => applyText("abc", edit(1, "X", "Y")), /conflict/);
  assert.throws(() => applyText("abc", edit(99, "", "Y")), /conflict/);
});

test("minimalChange : positions en unités UTF-16 comme CodeMirror", () => {
  const c = minimalChange("a🐦b", "a🐦c");
  assert.equal(c.from, 3); // "a" (1) + "🐦" (2 unités UTF-16)
  assert.equal(c.to, 4);
  assert.equal(c.insert, "c");
});

test("rebasePosition : opération distante avant la position locale", () => {
  // Insertion distante de 2 caractères avant pos=5 → pos rebasse à 7.
  const op = edit(1, "", "xx");
  assert.equal(rebasePosition(5, "local", op), 7);
});

test("rebasePosition : opération distante après → position inchangée", () => {
  const op = edit(10, "", "xx");
  assert.equal(rebasePosition(5, "local", op), 5);
});

test("rebasePosition : chevauchement → conflit", () => {
  const op = edit(3, "bc", "X");
  assert.throws(() => rebasePosition(4, "cd", op), /conflict/);
  // Insertion distante exactement à la position d'une suppression locale vide
  assert.throws(() => rebasePosition(3, "", edit(3, "b", "X")), /conflict/);
});

// --- Brouillons par session ---

function fakeStorage(): Storage {
  const m = new Map<string, string>();
  return {
    getItem: (k) => m.get(k) ?? null,
    setItem: (k, v) => void m.set(k, String(v)),
    removeItem: (k) => void m.delete(k),
    clear: () => m.clear(),
    key: (i) => [...m.keys()][i] ?? null,
    get length() {
      return m.size;
    },
  } as Storage;
}

test("brouillon : écriture/lecture/effacement avec clé par session", () => {
  const s = fakeStorage();
  const payload: DraftPayload = {
    text: "bonjour 🐦",
    rev: 4,
    shadow: "bonjour",
    pending: edit(7, "", " 🐦", "p1"),
    version: 2,
    flight: { request: edit(0, "", "x", "f1"), viewVersion: 1 },
  };
  writeDraft(s, 1, payload);
  writeDraft(s, 2, { ...payload, text: "autre session" });
  assert.equal(draftKey(1), "draft-1");
  assert.deepEqual(readDraft(s, 1), payload);
  assert.equal(readDraft(s, 2)?.text, "autre session");
  clearDraft(s, 1);
  assert.equal(readDraft(s, 1), undefined);
  assert.equal(readDraft(s, 2)?.text, "autre session"); // isolée
});

test("brouillon : JSON invalide ou absent → undefined", () => {
  const s = fakeStorage();
  assert.equal(readDraft(s, 9), undefined);
  s.setItem(draftKey(9), "{pas json");
  assert.equal(readDraft(s, 9), undefined);
});

// --- Parseur SSE ---

test("SseParser : événements fractionnés et commentaires : ping", () => {
  const p = new SseParser();
  assert.deepEqual(p.push("id: 1\nda"), []);
  assert.deepEqual(p.push('ta: {"rev":1}\n\n: ping\n\nda'), ['{"rev":1}']);
  assert.deepEqual(p.push('ta: {"rev":2}\n\n'), ['{"rev":2}']);
});

test("SseParser : Unicode dans le payload", () => {
  const p = new SseParser();
  const [data] = p.push('data: {"insert":"🐦 ét é"}\n\n');
  assert.equal(JSON.parse(data).insert, "🐦 ét é");
});

// --- Boucle d'écoute SSE ---

function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
  return new Response(stream, { status: 200 });
}

test("listenEvents : délivre les événements puis se reconnecte", async () => {
  const events: unknown[] = [];
  const connected: boolean[] = [];
  const urls: string[] = [];
  let calls = 0;
  let pauses = 0;
  const controller = new AbortController();
  const fetchImpl = (async (url: string) => {
    urls.push(url);
    calls++;
    return sseResponse(calls === 1 ? ['data: {"rev":1}\n\n'] : []);
  }) as typeof fetch;
  await listenEvents({
    getUrl: () => "http://x/events?after=0",
    headers: {},
    signal: controller.signal,
    isStopped: () => false,
    onEvent: (d) => events.push(d),
    onConnected: (c) => connected.push(c),
    fetchImpl,
    sleep: async () => {
      if (++pauses === 2) controller.abort();
    },
  });
  assert.deepEqual(events, [{ rev: 1 }]);
  assert.equal(calls, 2); // reconnexion après fin de stream
  assert.deepEqual(connected, [true, false, true, false]);
  assert.equal(urls.length, 2);
});

test("listenEvents : reprise après erreur réseau", async () => {
  const controller = new AbortController();
  let calls = 0;
  const events: unknown[] = [];
  const fetchImpl = (async () => {
    calls++;
    if (calls === 1) throw new Error("network down");
    return sseResponse(['data: {"rev":2}\n\n']);
  }) as typeof fetch;
  await listenEvents({
    getUrl: () => "http://x/events?after=1",
    headers: {},
    signal: controller.signal,
    isStopped: () => false,
    onEvent: (d) => {
      events.push(d);
      controller.abort();
    },
    onConnected: () => {},
    fetchImpl,
    sleep: async () => {},
  });
  assert.equal(calls, 2);
  assert.deepEqual(events, [{ rev: 2 }]);
});

test("listenEvents : onEvent qui lève (gap de révision) déclenche une reprise", async () => {
  const controller = new AbortController();
  let calls = 0;
  const seen: unknown[] = [];
  const fetchImpl = (async () => {
    calls++;
    if (calls === 1) return sseResponse(['data: {"rev":5}\n\n']); // gap : rev attendu 2
    return sseResponse(['data: {"rev":2}\n\n', 'data: {"rev":3}\n\n']);
  }) as typeof fetch;
  let rev = 1;
  await listenEvents({
    getUrl: () => `http://x/events?after=${rev}`,
    headers: {},
    signal: controller.signal,
    isStopped: () => false,
    onEvent: (d: any) => {
      if (d.rev !== rev + 1) throw new Error("gap");
      rev = d.rev;
      seen.push(d);
      if (rev === 3) controller.abort();
    },
    onConnected: () => {},
    fetchImpl,
    sleep: async () => {},
  });
  // La 1re connexion échoue sur le gap (rev=5 attendu 2) ; la reprise
  // demande after=1 et reçoit les revisions 2 puis 3.
  assert.equal(calls, 2);
  assert.deepEqual(seen, [{ rev: 2 }, { rev: 3 }]);
  assert.equal(rev, 3);
});

test("listenEvents : arrêt quand isStopped devient true (conflit)", async () => {
  const controller = new AbortController();
  let stopped = false;
  const connected: boolean[] = [];
  const fetchImpl = (async () =>
    sseResponse([
      'data: {"rev":1}\n\n',
      'data: {"rev":2}\n\n',
    ])) as typeof fetch;
  await listenEvents({
    getUrl: () => "http://x/events",
    headers: {},
    signal: controller.signal,
    isStopped: () => stopped,
    onEvent: () => {
      stopped = true; // conflit bloquant après le premier événement
    },
    onConnected: (c) => connected.push(c),
    fetchImpl,
    sleep: async () => {},
  });
  assert.deepEqual(connected, [true, false]);
});

test("listenEvents : abort libère l'abonnement", async () => {
  const controller = new AbortController();
  const fetchImpl = (async (_url: string, init?: RequestInit) => {
    controller.abort();
    if (init?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    return sseResponse([]);
  }) as typeof fetch;
  await listenEvents({
    getUrl: () => "http://x/events",
    headers: {},
    signal: controller.signal,
    isStopped: () => false,
    onEvent: () => {},
    onConnected: () => {},
    fetchImpl,
    sleep: async () => {},
  });
  assert.equal(controller.signal.aborted, true);
});
