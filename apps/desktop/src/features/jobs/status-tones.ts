import type { BatchStatus } from "@/lib/api/types";

export type Tone = "neutral" | "accent" | "info" | "ok" | "warn" | "danger";

export const BATCH_STATUS_LABEL: Record<BatchStatus, string> = {
  created: "Created", running: "Running", needs_review: "Needs review", completed: "Completed", failed: "Failed", cancelled: "Cancelled",
};
export const BATCH_STATUS_TONE: Record<BatchStatus, Tone> = {
  created: "neutral", running: "info", needs_review: "warn", completed: "ok", failed: "danger", cancelled: "neutral",
};
export const BATCH_STATUSES = Object.keys(BATCH_STATUS_LABEL) as BatchStatus[];

export function batchStatusLabel(status: string): string {
  return BATCH_STATUS_LABEL[status as BatchStatus] ?? status.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}
export function batchStatusTone(status: string): Tone {
  return BATCH_STATUS_TONE[status as BatchStatus] ?? "neutral";
}
