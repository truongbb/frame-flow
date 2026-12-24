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
  return detail.workflow_status === "none" && detail.ai_run?.state === "completed" ? "done" : "none";
}

export const useReviewState = (): ReviewState => useStudio(selectReviewState);
