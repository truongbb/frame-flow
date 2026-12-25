import { useMemo } from "react";
import { deepEqual } from "@/features/editor/model";
import type { EditorStoreState } from "@/features/editor/store";
import { buildPrimaryActionInput, primaryAction, secondaryRetry, type PrimaryAction, type PrimaryActionInput } from "./primary-action";
import { selectConflict, selectDirty, type StudioState } from "./studio-store";
import { useStudioSelector } from "./use-studio-spec";

export interface PrimaryActionView {
  action: PrimaryAction;
  /** What stays reachable when Save or Resolve conflict took its place: a running job's progress and Cancel, or the
   *  AI result that waits for approval. */
  behind: PrimaryAction | null;
  /** A retryable job that is not the primary action. */
  retry: ReturnType<typeof secondaryRetry>;
  /** The job a Retry acts on, primary or not. */
  retryJob: PrimaryActionInput["retryJob"];
}

function view(input: PrimaryActionInput): PrimaryActionView {
  const action = primaryAction(input);
  const behind = action.kind === "save" || action.kind === "resolveConflict"
    ? primaryAction({ ...input, dirty: false, conflict: false }) : null;
  return {
    action, retry: secondaryRetry(input), retryJob: input.retryJob,
    behind: behind && (behind.kind === "cancel" || behind.kind === "progress" || behind.kind === "reviewAI") ? behind : null,
  };
}

/** Returns the previous view while its input is equal, so playhead ticks don't re-render its readers. */
function viewReader(): (s: StudioState, e: EditorStoreState) => PrimaryActionView {
  let last: { input: PrimaryActionInput; view: PrimaryActionView } | null = null;
  const none: PrimaryActionView = { action: { kind: "none" }, behind: null, retry: null, retryJob: null };
  return (s, e) => {
    if (!s.detail) return none;
    const input = buildPrimaryActionInput(s.detail, e, { dirty: selectDirty(s, e), conflict: selectConflict(s, e) });
    if (!last || !deepEqual(last.input, input)) last = { input, view: view(input) };
    return last.view;
  };
}

/** What the top bar offers for the video's current state (primary-action.ts holds the rules). */
export function usePrimaryAction(): PrimaryActionView {
  const read = useMemo(() => viewReader(), []);
  return useStudioSelector(read);
}
