import type { BatchStatus, JobState } from "@/lib/api/types";

export const JOB_TERMINAL_OR_REVIEW: ReadonlySet<JobState> = new Set<JobState>(["completed", "failed", "cancelled", "waiting_review"]);
export const BATCH_TERMINAL: ReadonlySet<BatchStatus> = new Set<BatchStatus>(["completed", "failed", "cancelled"]);
export const ACTIVE_JOB_STATES: ReadonlySet<JobState> = new Set<JobState>(["created", "queued", "running"]);

/** Keys are M2 compute_source_review reasons (frontier error codes or literals). */
export const ATTENTION_COPY: Record<string, string> = {
  TTS_LOCAL_OOM: "Local voice paused because memory, swap, or free storage is low. Close memory-heavy apps or free storage, then retry the voice step.",
  LOCAL_PROVIDER_UNAVAILABLE: "The local provider is unavailable or system resources are low. Check Settings → Providers, close memory-heavy apps, then retry.",
  LOCAL_MODEL_MISSING: "A local model is missing. Install the selected model in Settings → Models, then retry.",
  TTS_LOCAL_FAILED: "Local voice synthesis failed. Open this video's Logs for details, then retry the voice step. Completed audio is kept.",
  TTS_LOCAL_UNAVAILABLE: "Local voice engine is unavailable. Check the voice model in Settings → Models.",
  MODEL_NOT_INSTALLED: "A required model is missing. Install it in Settings → Models, then retry this step.",
  MODEL_CORRUPT: "A model is damaged. Reinstall it in Settings → Models.",
  TOOL_NOT_INSTALLED: "The download tool is missing. Install yt-dlp in Settings → Download tool.",
  SOURCE_EXTRACTOR_FAILED: "The download tool could not read this video. Update yt-dlp in Settings and retry.",
  SOURCE_NETWORK_ERROR: "The video host could not be reached. Check the connection and retry.",
  SOURCE_RATE_LIMITED: "The video host is limiting requests. Wait a little, then retry.",
  SOURCE_UNAVAILABLE: "This video is unavailable, private, or has been removed.",
  SIDECAR_INTERRUPTED: "Processing stopped when the engine closed. Retry to continue.",
  PROXY_FAILED: "The preview copy could not be created. Retry this step.",
  PROVIDER_OUTCOME_UNKNOWN: "Provider request outcome unknown — retry may charge again",
  TTS_OVERFLOW: "Voice is too long for its subtitle timing. Check the subtitle extraction for repeated or very short cues; regenerate subtitles if needed, then rerun Translation and Voice.",
  DEPENDENCIES_STALE: "Subtitles or settings changed. Review the current subtitle extraction, then start a new Translation and Voice run. Retrying the old voice job keeps its old inputs.",
  segments_need_review: "Some subtitles need review (low confidence or OCR/speech disagreement)",
  EXTRACTION_REPLACEMENT_PENDING: "New subtitles are ready. Open Subtitle extraction and choose Use new subtitles before continuing.",
  VIETSUB_REVIEW_REQUIRED: "Vietsub translation is ready for review. Open the Editor, then generate voice when the subtitles are approved.",
  EXTRACTION_NO_CONTENT: "No subtitles or speech found",
  NO_AUDIO_STREAM: "No audio track",
  SPEND_CAP_REACHED: "Daily spend cap reached",
  SPEND_LIMIT_UNSET: "No daily cap set for the provider",
  SPEND_PRICE_UNKNOWN: "Provider price not set",
  SOURCE_AUTH_REQUIRED: "The video host denied access. Open the video in your browser, refresh cookies in Settings → Source cookies, then retry.",
  cancelled: "Cancelled",
  waiting_review: "Waiting for review",
};
export function attentionLabel(reason: string): string { return ATTENTION_COPY[reason] ?? reason.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase()); }

const JOB_KIND_LABEL: Record<string, string> = {
  download: "Download", proxy: "Preview copy", separate: "Audio separation", extract: "Subtitle extraction", translate: "Translation",
  tts: "Vietnamese voice", render: "Render", preview_render: "Preview render", model_install: "Model install", runtime_install: "Local libraries install", tool_update: "Tool update", cleanup: "Cleanup",
};
export function jobKindLabel(kind: string | null | undefined): string { return kind ? JOB_KIND_LABEL[kind] ?? kind : "—"; }
const JOB_STATE_LABEL: Record<string, string> = {
  created: "Waiting", queued: "Queued", running: "Running", waiting_review: "Waiting for review", completed: "Completed", failed: "Failed", cancelled: "Cancelled",
};
export function jobStateLabel(state: string | null | undefined): string { return state ? JOB_STATE_LABEL[state] ?? state : "—"; }
