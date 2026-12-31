import type { JobEvent } from "@/lib/api/types";
import { diffAttention, readSeen, writeSeen, type AttentionItem } from "./attention-model";
import type { SyncStatus } from "./sync-engine";

/** The part of the sync engine the watcher listens to. */
export interface WatchEngine {
  readonly status: SyncStatus;
  onStatus(listener: (status: SyncStatus) => void): () => void;
  onJobEvent(listener: (event: JobEvent, applied: boolean) => void): () => void;
}

export interface AttentionWatchDeps {
  engine: WatchEngine;
  load(): Promise<AttentionItem[]>;
  /** Called with the occurrences that were not announced before. */
  onFresh(items: AttentionItem[]): void;
  pollMs?: number;
  debounceMs?: number;
  /** Event-driven refreshes happen at most once per this many ms (the poll and "live" are not held back). */
  throttleMs?: number;
}

export const ATTENTION_POLL_MS = 30_000;
export const ATTENTION_DEBOUNCE_MS = 1_000;
export const ATTENTION_THROTTLE_MS = 10_000;

/**
 * Keeps asking the engine which videos wait for the user and reports each new occurrence once. It asks when the
 * connection becomes live, shortly after job events (the engine sends none for AI runs, hence also) every `pollMs`.
 * The first answer only seeds what is known, unless an earlier run left announced keys behind.
 * Returns the function that stops it.
 */
export function startAttentionWatch(deps: AttentionWatchDeps): () => void {
  const { engine, load, onFresh } = deps;
  const persisted = readSeen();
  let seen: Set<string> | null = persisted.size > 0 ? persisted : null;
  let stopped = false;
  let inflight = false;
  let again = false;
  let debounce: ReturnType<typeof setTimeout> | undefined;
  let lastStart = Number.NEGATIVE_INFINITY;

  async function refresh(): Promise<void> {
    if (stopped) return;
    if (inflight) { again = true; return; }
    inflight = true;
    lastStart = Date.now();
    try {
      const items = await load();
      if (stopped) return;
      const { fresh, next } = diffAttention(seen, items);
      seen = next;
      writeSeen(next);
      if (fresh.length > 0) onFresh(fresh);
    } catch {
      // The engine may be restarting; the next poll or event asks again.
    } finally {
      inflight = false;
      if (again && !stopped) { again = false; void refresh(); }
    }
  }

  function schedule(): void {
    clearTimeout(debounce);
    const wait = Math.max(
      deps.debounceMs ?? ATTENTION_DEBOUNCE_MS,
      lastStart + (deps.throttleMs ?? ATTENTION_THROTTLE_MS) - Date.now(),
    );
    debounce = setTimeout(() => { void refresh(); }, wait);
  }

  const offEvents = engine.onJobEvent((event) => { if (event.event_type === "state_changed") schedule(); });
  const offStatus = engine.onStatus((status) => { if (status === "live") void refresh(); });
  const timer = setInterval(() => { void refresh(); }, deps.pollMs ?? ATTENTION_POLL_MS);
  if (engine.status === "live") void refresh();
  return () => {
    stopped = true;
    offEvents();
    offStatus();
    clearInterval(timer);
    clearTimeout(debounce);
  };
}
