import type { IconName } from "@/lib/ui/Icon";
import type { Tone } from "@/features/jobs/status-tones";
import type { JobState, SourceSummaryModel } from "@/lib/api/types";

export type StageKey = "download" | "extract" | "translate" | "tts" | "render";
export type StageState = "pending" | "running" | "done" | "review" | "failed" | "skipped";
export interface Stage { key: StageKey; label: string; icon: IconName; state: StageState; detail: string }

const STAGES: { key: StageKey; label: string; icon: IconName }[] = [
  { key: "download", label: "Download", icon: "download" },
  { key: "extract", label: "Subtitles", icon: "captions" },
  { key: "translate", label: "Translation", icon: "translate" },
  { key: "tts", label: "Voice", icon: "mic" },
  { key: "render", label: "Render", icon: "render" },
];
/** Where each pipeline job kind sits on the card's stage strip. */
const KIND_STAGE: Record<string, StageKey> = {
  download: "download", proxy: "download", separate: "extract", extract: "extract", translate: "translate", tts: "tts",
  preview_render: "render", render: "render",
};
const ORDER: StageKey[] = STAGES.map((s) => s.key);

export const STAGE_TONE: Record<StageState, Tone> = {
  pending: "neutral", running: "info", done: "ok", review: "warn", failed: "danger", skipped: "neutral",
};
const STATE_TEXT: Record<StageState, string> = {
  pending: "Not started", running: "In progress", done: "Done", review: "Needs review", failed: "Failed", skipped: "Not needed",
};

function fromJob(state: JobState | null | undefined): StageState {
  switch (state) {
    case "completed": return "done";
    case "failed": case "cancelled": return "failed";
    case "waiting_review": return "review";
    case "queued": case "running": return "running";
    default: return "pending";
  }
}

/**
 * Derives the five stage badges of a video card from its summary. The review frontier is the furthest job of the
 * latest pipeline chain: stages before it are done, its own stage takes the job state, later stages are pending.
 * Download and subtitle extraction have their own stored status, which wins when known.
 */
export function pipelineStages(summary: SourceSummaryModel, liveState?: JobState | null, renderState?: JobState | null): Stage[] {
  const { source, review } = summary;
  const states: Record<StageKey, StageState> = { download: "pending", extract: "pending", translate: "pending", tts: "pending", render: "pending" };
  const frontier = review.job_kind ? KIND_STAGE[review.job_kind] : undefined;
  if (frontier) {
    const at = ORDER.indexOf(frontier);
    ORDER.forEach((k, i) => { if (i < at) states[k] = "done"; });
    const own = fromJob(liveState ?? review.job_state);
    // A finished chain tail that still hands off to a later job counts as done for its own stage.
    states[frontier] = review.job_kind === "preview_render" && own === "done" ? "pending"
      : own === "pending" && review.state === "processing" ? "running" : own;
  }
  states.download = source.source_status === "downloaded" ? "done"
    : source.source_status === "failed" ? "failed"
      : source.source_status === "downloading" ? "running" : states.download;
  switch (summary.active_extraction_status) {
    case "complete": states.extract = "done"; break;
    case "no_content": case "unsupported": states.extract = "review"; break;
    case "failed": states.extract = "failed"; break;
    case "queued": case "running": states.extract = "running"; break;
    default: break;
  }
  if (frontier === "extract" && ["failed", "cancelled"].includes(liveState ?? review.job_state ?? "")) states.extract = "failed";
  if (renderState) {
    const r = fromJob(renderState);
    if (r !== "pending") states.render = r;
  }
  return STAGES.map((s) => ({ ...s, state: states[s.key], detail: `${s.label}: ${STATE_TEXT[states[s.key]]}` }));
}
