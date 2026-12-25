// The studio's single primary action, picked from source state (P2 Task 1).
// Rules are evaluated in order; the first match wins. Pure: no React, no API calls.
import type { EditorStoreState } from "@/features/editor/store";
import { ACTIVE_JOB_STATES } from "@/features/jobs/states";
import { canStartFrom } from "@/features/sources/video-setup-model";
import type { JobKind, JobState, SetupStatus, SourceDetail, WorkflowMode } from "@/lib/api/types";

export interface PrimaryActionInput {
  setupStatus: SetupStatus;
  workflowStatus: SourceDetail["workflow_status"];
  workflowMode: WorkflowMode;                               // effective_workflow_mode
  reviewReasons: string[];                                  // review.reasons
  /** review.job_id/job_state when state ∈ failed|cancelled|waiting_review, whatever setup_status is.
   *  errorCode = "PROVIDER_OUTCOME_UNKNOWN" when review.reasons has it, else current_job?.error_code ?? null. */
  retryJob: { id: string; state: JobState; errorCode: string | null } | null;
  /** The active current_job (any kind, cancellable: true), else an active extract|translate|tts|render|preview_render job from jobs. */
  activeJob: { id: string; kind: JobKind; state: JobState; cancellable: boolean } | null;
  pendingExtraction: boolean;
  dirty: boolean; conflict: boolean;
  translationsPresent: boolean;                             // some segment voice_enabled && translated_text?.trim()
  voiceReady: boolean;                                      // preview.dependencies.voice_track.state === "current"
}

export type PrimaryAction =
  | { kind: "save" } | { kind: "resolveConflict" }
  | { kind: "progress"; reason: "downloading"; jobId: string | null }
  | { kind: "cancel"; jobId: string; jobKind: JobKind; cancellable: boolean }
  | { kind: "reviewSubtitles" }
  | { kind: "retry"; jobId: string; jobState: JobState; errorCode: string | null }
  | { kind: "reviewAI" } | { kind: "start"; mode: WorkflowMode }
  | { kind: "generateVoice" } | { kind: "export" } | { kind: "openOutput" } | { kind: "none" };

export type StartBlocker = "aiRunning" | "aiPaused" | "referenceMissing" | "referencePending" | "setupIncomplete" | "notStartable";

const CANCEL_KINDS: ReadonlySet<JobKind> = new Set<JobKind>(["extract", "translate", "tts", "render", "preview_render"]);
const RETRYABLE_STATES: ReadonlySet<JobState> = new Set<JobState>(["failed", "cancelled", "waiting_review"]);
/** Jobs outside current_job that can still be cancelled from the studio (voice and render). */
const CANCELLABLE_KINDS: ReadonlySet<JobKind> = new Set<JobKind>(["tts", "render", "preview_render"]);
const PROVIDER_OUTCOME_UNKNOWN = "PROVIDER_OUTCOME_UNKNOWN";

/** failed/cancelled retry jobs are always primary; a waiting_review one only once setup itself failed. */
function retryIsPrimary(i: PrimaryActionInput): boolean {
  const r = i.retryJob;
  if (!r || !RETRYABLE_STATES.has(r.state)) return false;
  return r.state !== "waiting_review" || i.setupStatus === "failed";
}

export function primaryAction(i: PrimaryActionInput): PrimaryAction {
  // 1. Unsaved or conflicted drafts first.
  if (i.conflict) return { kind: "resolveConflict" };
  if (i.dirty) return { kind: "save" };
  // 3. A queued or running job: the current_job of any kind (download, proxy and separate included;
  //    it arrives cancellable), or a pipeline, voice or render job.
  //    Checked before rule 2 so an active download keeps its Cancel.
  const a = i.activeJob;
  if (a && ACTIVE_JOB_STATES.has(a.state) && (a.cancellable || CANCEL_KINDS.has(a.kind)))
    return { kind: "cancel", jobId: a.id, jobKind: a.kind, cancellable: a.cancellable };
  // 2. Downloading with no cancellable job: progress only.
  if (i.setupStatus === "downloading") return { kind: "progress", reason: "downloading", jobId: a?.id ?? null };
  // 4. New subtitles waiting for review.
  if (i.pendingExtraction) return { kind: "reviewSubtitles" };
  // 5. Retry a failed, cancelled (or, when setup failed, waiting_review) job.
  if (i.retryJob && retryIsPrimary(i))
    return { kind: "retry", jobId: i.retryJob.id, jobState: i.retryJob.state, errorCode: i.retryJob.errorCode };
  // 6. AI run awaiting approval.
  if (i.workflowMode !== "manual" && i.workflowStatus === "awaiting_approval") return { kind: "reviewAI" };
  // 7. Start the pipeline. A paused run is continued or cancelled, never started over.
  const aiPaused = i.workflowMode !== "manual" && i.workflowStatus === "ai_needs_you";
  if (!aiPaused && (i.setupStatus === "ready_to_start" || i.setupStatus === "needs_setup") && canStartFrom(i.setupStatus, i.workflowMode === "ai_auto"))
    return { kind: "start", mode: i.workflowMode };
  // 8. Translations exist but the voice is not current.
  if (i.setupStatus === "review" && i.translationsPresent && !i.voiceReady) return { kind: "generateVoice" };
  // 9. Voice is current: export the full video.
  if (i.setupStatus === "review" && i.voiceReady) return { kind: "export" };
  // 10. Done.
  if (i.setupStatus === "done") return { kind: "openOutput" };
  // 11. An AI mode with nothing else to do (subtitles without a translation, a run that ended early): the AI can take
  //     over. A running or paused run has its own controls.
  if (i.workflowMode !== "manual" && i.workflowStatus !== "ai_running" && i.workflowStatus !== "ai_needs_you"
    && canStartFrom(i.setupStatus, i.workflowMode === "ai_auto")) return { kind: "start", mode: i.workflowMode };
  return { kind: "none" };
}

/** A retryable job that is not the primary action (e.g. waiting_review while setup is in review), shown as a secondary Retry; null when there is none or it is already primary. */
export function secondaryRetry(i: PrimaryActionInput): { jobId: string; jobState: JobState; errorCode: string | null } | null {
  const r = i.retryJob;
  if (!r || !RETRYABLE_STATES.has(r.state)) return null;
  if (primaryAction(i).kind === "retry") return null;
  return { jobId: r.id, jobState: r.state, errorCode: r.errorCode };
}

export function startBlockers(i: { setupStatus: SetupStatus; workflowMode: WorkflowMode; aiRunning: boolean;
  aiPaused?: boolean; referenceMissing: boolean; referencePending: boolean; setupErrorCount: number }): StartBlocker[] {
  const aiAuto = i.workflowMode === "ai_auto";
  const out: StartBlocker[] = [];
  if (i.aiRunning) out.push("aiRunning");
  if (i.aiPaused && i.workflowMode !== "manual") out.push("aiPaused");
  // AI auto picks a voice from the library itself, and pauses to ask when there is none.
  if (!aiAuto && i.referenceMissing) out.push("referenceMissing");
  if (i.referencePending) out.push("referencePending");
  if (!aiAuto && i.setupErrorCount > 0) out.push("setupIncomplete");
  if (!canStartFrom(i.setupStatus, aiAuto)) out.push("notStartable");
  return out;
}

function activeJobOf(detail: SourceDetail): PrimaryActionInput["activeJob"] {
  // current_job is cancelled through JobActions cancelOnly today.
  const cur = detail.current_job;
  if (cur && ACTIVE_JOB_STATES.has(cur.state)) return { id: cur.id, kind: cur.kind, state: cur.state, cancellable: true };
  // No active current_job: only a pipeline, voice or render job from jobs.
  const other = detail.jobs.find((j) => ACTIVE_JOB_STATES.has(j.state) && CANCEL_KINDS.has(j.kind));
  if (other) return { id: other.id, kind: other.kind, state: other.state, cancellable: CANCELLABLE_KINDS.has(other.kind) };
  return null;
}

function retryJobOf(detail: SourceDetail): PrimaryActionInput["retryJob"] {
  const { job_id: id, job_state: state, reasons } = detail.review;
  if (!id || !state || !RETRYABLE_STATES.has(state)) return null;
  const errorCode = reasons.includes(PROVIDER_OUTCOME_UNKNOWN) ? PROVIDER_OUTCOME_UNKNOWN : detail.current_job?.error_code ?? null;
  return { id, state, errorCode };
}

export function buildPrimaryActionInput(detail: SourceDetail, editor: EditorStoreState | null,
  flags: { dirty: boolean; conflict: boolean }): PrimaryActionInput {
  const segments = editor?.history?.present.segments ?? [];
  return {
    setupStatus: detail.setup_status,
    workflowStatus: detail.workflow_status,
    workflowMode: detail.effective_workflow_mode,
    reviewReasons: detail.review.reasons,
    retryJob: retryJobOf(detail),
    activeJob: activeJobOf(detail),
    pendingExtraction: detail.pending_extraction != null,
    dirty: flags.dirty,
    conflict: flags.conflict,
    translationsPresent: segments.some((s) => s.voice_enabled && !!s.translated_text?.trim()),
    voiceReady: editor?.derivedResources?.preview.dependencies.voice_track.state === "current",
  };
}
