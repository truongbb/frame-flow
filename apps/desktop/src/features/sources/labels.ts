import type { JobState, Platform } from "@/lib/api/types";

export const PLATFORM_LABEL: Record<Platform, string> = { bilibili: "Bilibili", douyin: "Douyin", rednote: "RedNote", local: "Local file" };
export const REVIEW_LABEL: Record<string, string> = { pending: "Waiting", processing: "Processing", ready: "Ready", needs_attention: "Needs attention", failed: "Failed" };
export function outputLabel(state: JobState | null): string {
  if (state === null) return "Not rendered";
  if (state === "completed") return "Rendered";
  if (state === "failed" || state === "cancelled") return "Render failed";
  return "Rendering";
}
