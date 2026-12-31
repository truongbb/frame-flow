import { paths } from "@/app/paths";

/** What a video waits for; the engine's `GET /attention` decides it. */
export type AttentionKind = "approve" | "needs_review" | "failed" | "ai_failed" | "ai_config";

export interface AttentionItem {
  project_id: string;
  project_name: string;
  source_id: string;
  title: string | null;
  kind: AttentionKind;
  /** Changes with each new occurrence, so one occurrence notifies once. */
  key: string;
}

export interface AttentionResponse { items: AttentionItem[] }

export const NOTIFY_ATTENTION_KEY = "frameflow.notifyAttention";
const SEEN_KEY = "frameflow.attentionSeen";

/**
 * Compares the current items with the keys already announced. `prev` is null before the first answer: that answer
 * only seeds the set, so videos that were waiting before the app started do not raise a burst of notifications.
 * The next set holds only the keys present now, so an occurrence that ends and starts again notifies again.
 */
export function diffAttention(prev: ReadonlySet<string> | null, items: readonly AttentionItem[]): { fresh: AttentionItem[]; next: Set<string> } {
  const next = new Set(items.map((i) => i.key));
  if (prev === null) return { fresh: [], next };
  const queued = new Set<string>();
  const fresh = items.filter((i) => {
    if (prev.has(i.key) || queued.has(i.key)) return false;
    queued.add(i.key);
    return true;
  });
  return { fresh, next };
}

/** Where the video's notification leads, matching the links on the video card. */
export function attentionPath(item: Pick<AttentionItem, "project_id" | "source_id" | "kind">): string {
  const { project_id: pid, source_id: sid } = item;
  switch (item.kind) {
    case "approve": return `${paths.editor(pid, sid)}?view=approve`;
    case "needs_review":
    case "ai_failed": return paths.source(pid, sid, "ai");
    case "ai_config": return `${paths.settings}?section=workflow&show=ai`;
    default: return paths.setup(pid, sid);
  }
}

type SeenStorage = Pick<Storage, "getItem" | "setItem">;

function defaultStorage(): SeenStorage | null {
  try { return localStorage; } catch { return null; }
}

/** The persisted announced keys; an empty set when nothing usable is stored. */
export function readSeen(storage: SeenStorage | null = defaultStorage()): Set<string> {
  try {
    const raw = storage?.getItem(SEEN_KEY);
    const value: unknown = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : []);
  } catch {
    return new Set();
  }
}

/** Remembers the announced keys, so a reloaded window knows what it already announced. */
export function writeSeen(keys: ReadonlySet<string>, storage: SeenStorage | null = defaultStorage()): void {
  try { storage?.setItem(SEEN_KEY, JSON.stringify([...keys])); } catch { /* The set still lives in memory. */ }
}

/** The "notify me" preference; on unless the user turned it off. */
export function readNotifyEnabled(storage: Pick<Storage, "getItem"> | null = defaultStorage()): boolean {
  try { return storage?.getItem(NOTIFY_ATTENTION_KEY) !== "off"; } catch { return true; }
}
