import { describe, expect, it } from "vitest";
import {
  buildPrimaryActionInput, primaryAction, secondaryRetry, startBlockers, type PrimaryActionInput,
} from "@/features/studio/primary-action";
import { canStartFrom } from "@/features/sources/video-setup-model";
import type { JobKind, SourceReviewModel } from "@/lib/api/types";
import { fx } from "../../support/fixtures";

function input(over: Partial<PrimaryActionInput> = {}): PrimaryActionInput {
  return {
    setupStatus: "needs_setup", workflowStatus: "none", workflowMode: "manual", reviewReasons: [],
    retryJob: null, activeJob: null, pendingExtraction: false, dirty: false, conflict: false,
    translationsPresent: false, voiceReady: false, ...over,
  };
}
function job(kind: JobKind): NonNullable<PrimaryActionInput["activeJob"]> {
  return { id: `j-${kind}`, kind, state: "running", cancellable: true };
}

describe("primaryAction", () => {
  it("1 dirty or conflicted drafts make Save (or resolve) win over everything", () => {
    expect(primaryAction(input({ dirty: true, setupStatus: "review", activeJob: job("render") }))).toEqual({ kind: "save" });
    expect(primaryAction(input({ conflict: true, dirty: true }))).toEqual({ kind: "resolveConflict" });
  });
  it("2 downloading with no active job shows progress and no action", () =>
    expect(primaryAction(input({ setupStatus: "downloading" }))).toEqual({ kind: "progress", reason: "downloading", jobId: null }));
  it.each([
    ["download", "downloading"], ["proxy", "processing"], ["separate", "processing"],
  ] as const)("3 an active current_job of any kind (%s) offers Cancel", (kind, setup_status) => {
    const d = fx.sourceDetail({ setup_status, current_job: fx.job({ id: `c-${kind}`, kind, state: "running" }) });
    expect(primaryAction(buildPrimaryActionInput(d, null, { dirty: false, conflict: false })))
      .toEqual({ kind: "cancel", jobId: `c-${kind}`, jobKind: kind, cancellable: true });
  });
  it("3 a queued or running pipeline, voice or render job offers Cancel", () => {
    for (const kind of ["extract", "translate", "tts", "render", "preview_render"] as const)
      expect(primaryAction(input({ setupStatus: "processing", activeJob: job(kind) }))).toMatchObject({ kind: "cancel", jobKind: kind });
  });
  it.each(["ai_review", "ai_auto"] as const)("11 %s can start on a video with nothing else to do", (workflowMode) => {
    for (const setupStatus of ["review", "failed"] as const)
      expect(primaryAction(input({ setupStatus, workflowMode }))).toEqual({ kind: "start", mode: workflowMode });
    // A run that is going, or paused for the user, has its own controls.
    for (const workflowStatus of ["ai_running", "ai_needs_you"] as const)
      expect(primaryAction(input({ setupStatus: "review", workflowMode, workflowStatus }))).toEqual({ kind: "none" });
    // Voice and export still come first.
    expect(primaryAction(input({ setupStatus: "review", workflowMode, translationsPresent: true }))).toEqual({ kind: "generateVoice" });
    expect(primaryAction(input({ setupStatus: "review", workflowMode, voiceReady: true }))).toEqual({ kind: "export" });
  });
  it("4 a pending extraction asks to review new subtitles", () =>
    expect(primaryAction(input({ setupStatus: "review", pendingExtraction: true }))).toEqual({ kind: "reviewSubtitles" }));
  it("5 failed offers Retry of the failed job, carrying its error code", () =>
    expect(primaryAction(input({ setupStatus: "failed", retryJob: { id: "j1", state: "failed", errorCode: "PROVIDER_OUTCOME_UNKNOWN" } })))
      .toEqual({ kind: "retry", jobId: "j1", jobState: "failed", errorCode: "PROVIDER_OUTCOME_UNKNOWN" }));
  it.each(["failed", "cancelled"] as const)("5 a %s review job offers Retry whatever the setup status", (state) => {
    for (const setupStatus of ["review", "ready_to_start", "done"] as const)
      expect(primaryAction(input({ setupStatus, translationsPresent: true, retryJob: { id: "j2", state, errorCode: null } })))
        .toEqual({ kind: "retry", jobId: "j2", jobState: state, errorCode: null });
  });
  it("5 a waiting_review job is primary only when setup failed; otherwise it stays a secondary retry", () => {
    const retryJob = { id: "j3", state: "waiting_review" as const, errorCode: "TTS_FAILED" };
    expect(primaryAction(input({ setupStatus: "failed", retryJob }))).toEqual({ kind: "retry", jobId: "j3", jobState: "waiting_review", errorCode: "TTS_FAILED" });
    expect(primaryAction(input({ setupStatus: "review", translationsPresent: true, retryJob })).kind).toBe("generateVoice");
    expect(secondaryRetry(input({ setupStatus: "review", translationsPresent: true, retryJob }))).toEqual({ jobId: "j3", jobState: "waiting_review", errorCode: "TTS_FAILED" });
    expect(secondaryRetry(input({ setupStatus: "failed", retryJob }))).toBeNull();   // already the primary action
  });
  it("5 failed without a retryable job gives none (Start new pipeline stays in ⋯)", () =>
    expect(primaryAction(input({ setupStatus: "failed" }))).toEqual({ kind: "none" }));
  it("buildPrimaryActionInput derives retryJob and its error code", () => {
    const base: { review: SourceReviewModel } = { review: fx.review({ job_id: "r1", job_state: "cancelled", job_kind: "tts", reasons: [] }) };
    expect(buildPrimaryActionInput(fx.sourceDetail({ ...base, current_job: { id: "r1", error_code: "TTS_FAILED" } }), null, { dirty: false, conflict: false }).retryJob)
      .toEqual({ id: "r1", state: "cancelled", errorCode: "TTS_FAILED" });
    expect(buildPrimaryActionInput(fx.sourceDetail({ review: { ...base.review, reasons: ["PROVIDER_OUTCOME_UNKNOWN"] } }), null, { dirty: false, conflict: false }).retryJob?.errorCode)
      .toBe("PROVIDER_OUTCOME_UNKNOWN");
    expect(buildPrimaryActionInput(fx.sourceDetail({ review: { ...base.review, job_state: "completed" } }), null, { dirty: false, conflict: false }).retryJob).toBeNull();
  });
  it("6 AI awaiting approval opens the AI review", () =>
    expect(primaryAction(input({ setupStatus: "review", workflowMode: "ai_review", workflowStatus: "awaiting_approval" }))).toEqual({ kind: "reviewAI" }));
  it("6 manual mode never offers AI review", () =>
    expect(primaryAction(input({ setupStatus: "review", workflowStatus: "awaiting_approval", translationsPresent: true }))).toEqual({ kind: "generateVoice" }));
  it("7 ready_to_start starts; needs_setup starts only when canStartFrom allows it (ai_auto)", () => {
    expect(primaryAction(input({ setupStatus: "ready_to_start" }))).toEqual({ kind: "start", mode: "manual" });
    expect(primaryAction(input({ setupStatus: "needs_setup", workflowMode: "ai_auto" }))).toEqual({ kind: "start", mode: "ai_auto" });
    expect(primaryAction(input({ setupStatus: "needs_setup" }))).toEqual({ kind: "none" });
  });
  it("8 review with translations and no current voice generates voice", () =>
    expect(primaryAction(input({ setupStatus: "review", translationsPresent: true }))).toEqual({ kind: "generateVoice" }));
  it("9 review with a current voice exports the full video", () =>
    expect(primaryAction(input({ setupStatus: "review", translationsPresent: true, voiceReady: true }))).toEqual({ kind: "export" }));
  it("10 done opens the output folder", () =>
    expect(primaryAction(input({ setupStatus: "done" }))).toEqual({ kind: "openOutput" }));
  it("precedence with the real canStartFrom: restarting from review/done is not primary", () => {
    expect(canStartFrom("review")).toBe(true); expect(canStartFrom("done")).toBe(true);
    expect(primaryAction(input({ setupStatus: "review", translationsPresent: true })).kind).toBe("generateVoice");
    expect(primaryAction(input({ setupStatus: "review", translationsPresent: true, voiceReady: true })).kind).toBe("export");
    expect(primaryAction(input({ setupStatus: "done", voiceReady: true })).kind).toBe("openOutput");
  });
  it("startBlockers says why Start is disabled", () => {
    expect(startBlockers({ setupStatus: "ready_to_start", workflowMode: "manual", aiRunning: false, referenceMissing: true, referencePending: false, setupErrorCount: 1 }))
      .toEqual(["referenceMissing", "setupIncomplete"]);
    expect(startBlockers({ setupStatus: "needs_setup", workflowMode: "ai_auto", aiRunning: false, referenceMissing: true, referencePending: false, setupErrorCount: 3 })).toEqual([]);
    expect(startBlockers({ setupStatus: "ready_to_start", workflowMode: "ai_review", aiRunning: false, referenceMissing: true, referencePending: false, setupErrorCount: 0 }))
      .toEqual(["referenceMissing"]);
    // A clip that was picked but not saved would be ignored by the run.
    expect(startBlockers({ setupStatus: "needs_setup", workflowMode: "ai_auto", aiRunning: false, referenceMissing: true, referencePending: true, setupErrorCount: 0 }))
      .toEqual(["referencePending"]);
  });
  it("buildPrimaryActionInput takes the active job from current_job, else from jobs", () => {
    const d = fx.sourceDetail({ current_job: null, jobs: [fx.job({ id: "t1", kind: "tts", state: "running" })] });
    expect(buildPrimaryActionInput(d, null, { dirty: false, conflict: false }).activeJob).toMatchObject({ id: "t1", kind: "tts", cancellable: true });
  });
  it("buildPrimaryActionInput falls back from a non-active current_job to an active tts job in jobs", () => {
    const d = fx.sourceDetail({ setup_status: "review", current_job: fx.job({ id: "c1", kind: "extract", state: "completed" }),
      jobs: [fx.job({ id: "t1", kind: "tts", state: "running" })] });
    const i = buildPrimaryActionInput(d, null, { dirty: false, conflict: false });
    expect(i.activeJob).toEqual({ id: "t1", kind: "tts", state: "running", cancellable: true });
    expect(primaryAction(i)).toEqual({ kind: "cancel", jobId: "t1", jobKind: "tts", cancellable: true });
  });
  it("buildPrimaryActionInput looks in jobs only for pipeline, voice or render kinds", () => {
    const d = fx.sourceDetail({ current_job: null, jobs: [fx.job({ id: "x1", kind: "proxy", state: "running" })] });
    expect(buildPrimaryActionInput(d, null, { dirty: false, conflict: false }).activeJob).toBeNull();
  });
});
