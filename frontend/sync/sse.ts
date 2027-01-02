// #248 : écoute SSE des opérations de transcript, extraite d'App.vue.
// Le parseur incrémental et la boucle de reconnexion sont testables avec un
// fetch et un sleep injectés ; l'abonnement est libéré via AbortSignal.

export class SseParser {
  private buf = "";

  /** Pousse un chunk décodé ; retourne les payloads `data:` complets. */
  push(value: string): string[] {
    this.buf += value;
    const events: string[] = [];
    let end;
    while ((end = this.buf.indexOf("\n\n")) >= 0) {
      const data = this.buf
        .slice(0, end)
        .split("\n")
        .find((l) => l.startsWith("data: "));
      this.buf = this.buf.slice(end + 2);
      if (data) events.push(data.slice(6));
    }
    return events;
  }
}

export interface ListenOptions {
  /** URL courante de la stream ; appelée à chaque (re)connexion. */
  getUrl: () => string;
  headers: Record<string, string>;
  signal: AbortSignal;
  /** true quand la synchronisation doit s'arrêter (conflit bloquant). */
  isStopped: () => boolean;
  /** Traite un événement ; peut lever pour déclencher une reprise. */
  onEvent: (data: unknown, signal: AbortSignal) => void;
  onConnected: (connected: boolean) => void;
  fetchImpl?: typeof fetch;
  retryDelayMs?: number;
  sleep?: (ms: number) => Promise<void>;
}

/** Boucle d'écoute SSE avec reconnexion automatique (450 ms par défaut). */
export async function listenEvents(options: ListenOptions): Promise<void> {
  const {
    getUrl,
    headers,
    signal,
    isStopped,
    onEvent,
    onConnected,
    fetchImpl = fetch,
    retryDelayMs = 450,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  } = options;
  while (!signal.aborted && !isStopped()) {
    try {
      const r = await fetchImpl(getUrl(), { headers, signal });
      if (!r.ok) throw Error(String(r.status));
      if (!signal.aborted) onConnected(true);
      const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
      const parser = new SseParser();
      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const data of parser.push(value)) {
          onEvent(JSON.parse(data), signal);
          if (isStopped() || signal.aborted) {
            if (isStopped() && !signal.aborted) onConnected(false);
            return;
          }
        }
      }
    } catch {
      // Erreur réseau, HTTP ou gap de révision : reconnexion plus bas.
    }
    if (!signal.aborted) onConnected(false);
    await sleep(retryDelayMs);
  }
}
