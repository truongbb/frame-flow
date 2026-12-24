import type { StudioState } from "./studio-store";
import { useStudio } from "./StudioContext";

/**
 * Where the video stands for the "Review video" screen.
 * - `waiting`: the AI finished and nobody has rendered the final video from its result yet.
 * - `done`: the AI's result has its final video; the screen stays reachable to ask for changes.
 * - `none`: nothing to review (manual mode, or the AI has not finished).
 */
export type ReviewState = "waiting" | "done" | "none";

export function selectReviewState({ detail }: Pick<StudioState, "detail">): ReviewState {
  if (!detail || detail.effective_workflow_mode === "manual") return "none";
  if (detail.workflow_status === "awaiting_approval") return "waiting";
  // A run from the old manual AI tab leaves nothing this screen can show or continue.
  const run = detail.ai_run;
  return detail.workflow_status === "none" && run?.state === "completed" && run.mode !== "manual_tab" ? "done" : "none";
}

export const useReviewState = (): ReviewState => useStudio(selectReviewState);
