import { translate, type MessageKey } from "@/i18n";
import type { BatchStatus } from "@/lib/api/types";

export type Tone = "neutral" | "accent" | "info" | "ok" | "warn" | "danger";

export const BATCH_STATUSES: BatchStatus[] = ["created", "running", "needs_review", "completed", "failed", "cancelled"];
export const BATCH_STATUS_TONE: Record<BatchStatus, Tone> = {
  created: "neutral", running: "info", needs_review: "warn", completed: "ok", failed: "danger", cancelled: "neutral",
};
const BATCH_STATUS_KEYS: ReadonlyMap<string, MessageKey> = new Map(
  BATCH_STATUSES.map((status): [string, MessageKey] => [status, `library.batchStatus.${status}`]),
);

export function batchStatusLabel(status: string): string {
  const key = BATCH_STATUS_KEYS.get(status);
  return key ? translate(key) : status.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}
export function batchStatusTone(status: string): Tone {
  return BATCH_STATUS_TONE[status as BatchStatus] ?? "neutral";
}
