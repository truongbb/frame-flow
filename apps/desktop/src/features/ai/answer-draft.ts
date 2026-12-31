import { useSyncExternalStore } from "react";

/** The owner's typed answer to a paused AI run, shared by the AI panel and the Studio banner so
 *  whichever Resume button is pressed sends it. Kept in memory only, per run id. */
const drafts = new Map<string, string>();
const listeners = new Set<() => void>();

export function setAnswerDraft(runId: string, text: string): void {
  if (text) drafts.set(runId, text); else drafts.delete(runId);
  listeners.forEach((l) => l());
}

export function answerDraft(runId: string): string {
  return drafts.get(runId) ?? "";
}

export function useAnswerDraft(runId: string | null | undefined): string {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => (runId ? answerDraft(runId) : ""),
  );
}
