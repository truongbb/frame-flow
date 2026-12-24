import { hasMessage, translate, type MessageKey } from "@/i18n";
import type { BatchStatus, JobState } from "@/lib/api/types";

export const JOB_TERMINAL_OR_REVIEW: ReadonlySet<JobState> = new Set<JobState>(["completed", "failed", "cancelled", "waiting_review"]);
export const BATCH_TERMINAL: ReadonlySet<BatchStatus> = new Set<BatchStatus>(["completed", "failed", "cancelled"]);
export const ACTIVE_JOB_STATES: ReadonlySet<JobState> = new Set<JobState>(["created", "queued", "running"]);

/** Keys are M2 compute_source_review reasons (frontier error codes or literals). */
const ATTENTION_REASONS = [
  "TTS_LOCAL_OOM", "LOCAL_PROVIDER_UNAVAILABLE", "LOCAL_MODEL_MISSING", "TTS_LOCAL_FAILED", "TTS_LOCAL_UNAVAILABLE", "MODEL_NOT_INSTALLED",
  "MODEL_CORRUPT", "TOOL_NOT_INSTALLED", "SOURCE_EXTRACTOR_FAILED", "SOURCE_NETWORK_ERROR", "SOURCE_RATE_LIMITED", "SOURCE_UNAVAILABLE",
  "SIDECAR_INTERRUPTED", "PROXY_FAILED", "PROVIDER_OUTCOME_UNKNOWN", "TTS_OVERFLOW", "DEPENDENCIES_STALE", "segments_need_review",
  "EXTRACTION_REPLACEMENT_PENDING", "VIETSUB_REVIEW_REQUIRED", "EXTRACTION_NO_CONTENT", "NO_AUDIO_STREAM", "SPEND_CAP_REACHED",
  "SPEND_LIMIT_UNSET", "SPEND_PRICE_UNKNOWN", "SOURCE_AUTH_REQUIRED", "cancelled", "waiting_review",
] as const;
const ATTENTION_KEYS: ReadonlyMap<string, MessageKey> = new Map(
  ATTENTION_REASONS.map((reason): [string, MessageKey] => [reason, `batch.jobs.attention.${reason}`]),
);
export function attentionLabel(reason: string): string {
  const key = ATTENTION_KEYS.get(reason);
  if (key) return translate(key);
  const error = `errors.${reason}`;
  return hasMessage(error) ? translate(error) : reason.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}

/** P1's `jobs.kinds.*`; an unknown kind is shown as received. */
export function jobKindLabel(kind: string | null | undefined): string {
  if (!kind) return "—";
  const key = `jobs.kinds.${kind}`;
  return hasMessage(key) ? translate(key) : kind;
}
/** P1's `jobs.states.*`; an unknown state is shown as received. */
export function jobStateLabel(state: string | null | undefined): string {
  if (!state) return "—";
  const key = `jobs.states.${state}`;
  return hasMessage(key) ? translate(key) : state;
}
