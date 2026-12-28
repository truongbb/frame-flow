import type { StudioState } from "./studio-store";
import { useStudio } from "./StudioContext";

/**
 * Where the video stands for the "Review video" screen.
 * - `waiting`: the AI finished and nobody has rendered the final video from its result yet.
 * - `done`: the AI's result has its final video; the screen stays reachable to ask for changes.
 * - `none`: nothing to review (the AI has not finished).
 */
export type ReviewState = "waiting" | "done" | "none";

export function selectReviewState({ detail }: Pick<StudioState, "detail">): ReviewState {
  if (!detail) return "none";
  if (detail.workflow_status === "awaiting_approval") return "waiting";
  const run = detail.ai_run;
  return detail.workflow_status === "none" && run?.state === "completed" ? "done" : "none";
}

export const useReviewState = (): ReviewState => useStudio(selectReviewState);
