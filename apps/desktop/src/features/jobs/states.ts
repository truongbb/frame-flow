import type { BatchStatus, JobState } from "@/lib/api/types";

export const JOB_TERMINAL_OR_REVIEW: ReadonlySet<JobState> = new Set<JobState>(["completed", "failed", "cancelled", "waiting_review"]);
export const BATCH_TERMINAL: ReadonlySet<BatchStatus> = new Set<BatchStatus>(["completed", "failed", "cancelled"]);
export const ACTIVE_JOB_STATES: ReadonlySet<JobState> = new Set<JobState>(["created", "queued", "running"]);

/** Keys are M2 compute_source_review reasons (frontier error codes or literals). */
export const ATTENTION_COPY: Record<string, string> = {
  PROVIDER_OUTCOME_UNKNOWN: "Provider request outcome unknown — retry may charge again",
  TTS_OVERFLOW: "Voice too long for its slot",
  segments_need_review: "Some subtitles need review (low confidence or OCR/speech disagreement)",
  EXTRACTION_REPLACEMENT_PENDING: "New extraction waiting for review",
  EXTRACTION_NO_CONTENT: "No subtitles or speech found",
  NO_AUDIO_STREAM: "No audio track",
  SPEND_CAP_REACHED: "Daily spend cap reached",
  SPEND_LIMIT_UNSET: "No daily cap set for the provider",
  SPEND_PRICE_UNKNOWN: "Provider price not set",
  SOURCE_AUTH_REQUIRED: "Login or fresh cookies required",
  cancelled: "Cancelled",
  waiting_review: "Waiting for review",
};
export function attentionLabel(reason: string): string { return ATTENTION_COPY[reason] ?? reason; }

const JOB_KIND_LABEL: Record<string, string> = {
  download: "Download", proxy: "Preview copy", separate: "Audio separation", extract: "Subtitle extraction", translate: "Translation",
  tts: "Vietnamese voice", render: "Render", preview_render: "Preview render", model_install: "Model install", tool_update: "Tool update", cleanup: "Cleanup",
};
export function jobKindLabel(kind: string | null | undefined): string { return kind ? JOB_KIND_LABEL[kind] ?? kind : "—"; }
const JOB_STATE_LABEL: Record<string, string> = {
  created: "Waiting", queued: "Queued", running: "Running", waiting_review: "Waiting for review", completed: "Completed", failed: "Failed", cancelled: "Cancelled",
};
export function jobStateLabel(state: string | null | undefined): string { return state ? JOB_STATE_LABEL[state] ?? state : "—"; }
