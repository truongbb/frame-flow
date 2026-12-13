// Bounded, coalescing undo/redo over immutable drafts (M7 Task 8, canonical Task 10 part 2).
// History covers only the unsaved draft: a successful save calls resetHistory with the committed state.

export const HISTORY_LIMIT = 200;
export const COALESCE_WINDOW_MS = 1000;

export interface History<T> {
  past: readonly T[];
  present: T;
  future: readonly T[];
  lastKey: string | null;
  lastAt: number;
}

export function createHistory<T>(present: T): History<T> {
  return { past: [], present, future: [], lastKey: null, lastAt: 0 };
}

/**
 * Pushes `next`, or replaces the present when it continues the previous edit: the same coalesceKey and
 * either a whole gesture ("gesture:" prefix) or within COALESCE_WINDOW_MS. Always clears redo.
 */
export function record<T>(
  h: History<T>,
  next: T,
  opts: { coalesceKey?: string; now?: number } = {},
): History<T> {
  if (next === h.present) return h;
  const key = opts.coalesceKey ?? null;
  const now = opts.now ?? Date.now();
  const coalesce =
    key !== null &&
    key === h.lastKey &&
    (key.startsWith("gesture:") || now - h.lastAt <= COALESCE_WINDOW_MS);
  const past = coalesce ? h.past : [...h.past, h.present].slice(-HISTORY_LIMIT);
  return { past, present: next, future: [], lastKey: key, lastAt: now };
}

export function undo<T>(h: History<T>): History<T> {
  if (h.past.length === 0) return h;
  return {
    past: h.past.slice(0, -1),
    present: h.past[h.past.length - 1],
    future: [h.present, ...h.future],
    lastKey: null,
    lastAt: h.lastAt,
  };
}

export function redo<T>(h: History<T>): History<T> {
  if (h.future.length === 0) return h;
  return {
    past: [...h.past, h.present].slice(-HISTORY_LIMIT),
    present: h.future[0],
    future: h.future.slice(1),
    lastKey: null,
    lastAt: h.lastAt,
  };
}

export function canUndo(h: History<unknown>): boolean {
  return h.past.length > 0;
}
export function canRedo(h: History<unknown>): boolean {
  return h.future.length > 0;
}
export function resetHistory<T>(present: T): History<T> {
  return createHistory(present);
}
