import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, within } from "@testing-library/react";
import { useLocation } from "react-router";
import { SourceCard } from "@/features/sources/SourceCard";
import { pipelineStages } from "@/features/sources/pipeline-stages";
import { platformLabel } from "@/features/sources/labels";
import { attentionLabel } from "@/features/jobs/states";
import { translateIn } from "@/i18n";
import type { SourceSummaryModel } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { apiError, createMockApi } from "../../support/mock-api";
import { ToastViewport } from "@/lib/ui/notifications";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

type Run = NonNullable<SourceSummaryModel["ai_run"]>;
const run = (o: Partial<Run> = {}): Run => ({ id: "r1", state: "running", step: "tool", detail: "AI đang tạo voice · 12/26", turn_count: 7, max_turns: 40, error: null, pending: {}, ...o });
const aiSummary = (o: Parameters<typeof fx.sourceSummary>[0] = {}) =>
  fx.sourceSummary({ active_extraction_status: "complete", ...o });
const draw = (summary: SourceSummaryModel) => renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
const states = (summary: SourceSummaryModel) => pipelineStages(summary).map((s) => s.state);

describe("workflow status pill", () => {
  it("is absent for none", () => {
    draw(aiSummary({ workflow_status: "none" }));
    expect(document.querySelector('[data-slot="workflow-status"]')).toBeNull();
  });
  it.each([
    ["ai_running", "AI running", "info"], ["ai_needs_you", "AI needs you", "warn"],
  ] as const)("shows %s", (status, label, tone) => {
    draw(aiSummary({ workflow_status: status, ai_run: run() }));
    const pill = document.querySelector('[data-slot="workflow-status"]');
    expect(pill).toHaveTextContent(label);
    expect(pill).toHaveAttribute("data-tone", tone);
  });
  it("opens the approval view from Awaiting approval", () => {
    draw(aiSummary({ workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(screen.getByRole("link", { name: "Awaiting approval" })).toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
  });
  it("says why the AI stopped, and nothing while it runs", () => {
    const stopped = run({ state: "failed", step: "failed", detail: null, error: "Could not connect to the API endpoint" });
    draw(aiSummary({ ai_run: stopped }));
    expect(screen.getByText("AI stopped: Could not connect to the AI service.")).toBeInTheDocument();
    cleanup();
    draw(aiSummary({ workflow_status: "ai_running", ai_run: run({ error: null }) }));
    expect(screen.queryByText(/^AI stopped/)).toBeNull();
  });
  it("opens the AI panel from AI needs you", () => {
    draw(aiSummary({ workflow_status: "ai_needs_you", ai_run: run({ state: "waiting_review" }) }));
    expect(screen.getByRole("link", { name: "AI needs you" })).toHaveAttribute("href", "/projects/p1/sources/s1?panel=ai");
  });
  it("says what a paused run has left to check", () => {
    draw(aiSummary({ workflow_status: "ai_needs_you", ai_run: run({ state: "waiting_review", step: "review_required",
      error: "The AI run exhausted its repair limit.", pending: { audio_review_required: 3, preview_review_required: 1 } }) }));
    expect(screen.getByText(/^AI stopped/)).toHaveTextContent(
      "The AI used all of its repairs before finishing. Still missing: the AI has not listened to 3 voice lines; the AI has not checked the preview.");
  });
  it("links AI setup needed to the AI workflow settings", () => {
    draw(aiSummary({ workflow_status: "ai_config_missing" }));
    expect(screen.getByRole("link", { name: "AI setup needed" })).toHaveAttribute("href", "/settings?section=workflow&show=ai");
  });
});

describe("download retry exhaustion", () => {
  it("explains the bounded automatic network retry count after exhaustion", () => {
    const job = {
      ...fx.job({ id: "download-1", kind: "download", state: "failed", error_code: "SOURCE_NETWORK_ERROR", attempts: 11, max_attempts: 4 }),
    };
    draw(fx.sourceSummary({ setup_status: "failed", source: { source_status: "failed" }, current_job: job,
      review: { state: "failed", reasons: ["SOURCE_NETWORK_ERROR"], job_id: job.id, job_kind: "download", job_state: "failed" } }));
    expect(screen.getByText("The download still failed after 11 attempts because of the network. Automatic retrying has stopped.")).toBeVisible();
    expect(screen.getByRole("button", { name: /after 11 attempts/ })).toBeVisible();
  });
  it("still says so when the failed download is not the current job", () => {
    const job = fx.job({ id: "download-1", revision: 7, kind: "download", state: "failed", error_code: "SOURCE_NETWORK_ERROR", attempts: 6, max_attempts: 11 });
    useSyncStore.getState().applyJobSnapshot(job);
    draw(fx.sourceSummary({ setup_status: "failed", source: { source_status: "failed" }, current_job: null,
      review: { state: "failed", reasons: ["SOURCE_NETWORK_ERROR"], job_id: job.id, job_kind: "download", job_state: "failed", job_revision: 7 } }));
    expect(screen.getByText(/failed after 6 attempts/)).toBeVisible();
  });
});

describe("waiting for an automatic retry", () => {
  const event = { sequence: 9, job_id: "download-1", project_id: "p1", source_video_id: "s1", job_revision: 4, batch_id: null, batch_revision: null,
    event_type: "state_changed" as const, state: "queued" as const, step: "queued", progress: null, artifact_id: null,
    created_at: "2026-12-30T07:00:00Z", message: "Network error, retrying in 300 s (5/10)" };
  const queued = (attempts: number) => {
    const job = fx.job({ id: "download-1", revision: 4, kind: "download", state: "queued", step: "queued", attempts, max_attempts: 11 });
    return fx.sourceSummary({ setup_status: "downloading", source: { source_status: "queued" }, current_job: job,
      review: { state: "processing", job_id: job.id, job_kind: "download", job_state: "queued", job_revision: 4 } });
  };
  it("says when a download is tried again, and out of how many", () => {
    const created_at = new Date().toISOString();
    useSyncStore.getState().applyJobEvent({ ...event, created_at });
    draw(queued(5));
    const at = new Date(Date.parse(created_at) + 300_000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    expect(screen.getAllByText(`Network error. Retrying automatically at ${at} (5/10)`).length).toBeGreaterThan(0);
    expect(screen.getByText("Waiting to retry")).toBeVisible();
  });
  it("shows the queued state when a retry time has passed", () => {
    useSyncStore.getState().applyJobEvent({ ...event, created_at: new Date(Date.now() - 360_000).toISOString() });
    draw(queued(5));
    expect(screen.queryByText(/Retrying automatically at/)).toBeNull();
    expect(screen.getAllByText("Queued to try again — 5 attempts so far").length).toBeGreaterThan(0);
    expect(screen.getByText("Waiting to retry")).toBeVisible();
  });
  it("clears an elapsed retry time while the worker is still busy", () => {
    vi.useFakeTimers();
    try {
      const created_at = new Date().toISOString();
      useSyncStore.getState().applyJobEvent({ ...event, created_at });
      draw(queued(5));
      expect(screen.getAllByText(/Retrying automatically at/).length).toBeGreaterThan(0);
      act(() => { vi.advanceTimersByTime(300_001); });
      expect(screen.queryByText(/Retrying automatically at/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
  it("still says it is a retry when the event was not seen", () => {
    draw(queued(1));
    expect(screen.getAllByText("Queued to try again — 1 attempt so far").length).toBeGreaterThan(0);
    expect(screen.getByText("Waiting to retry")).toBeVisible();
  });
  it("says when a queued AI run tries again, not that it needs the user", () => {
    draw(aiSummary({ setup_status: "review", workflow_status: "ai_running", ai_run: run({ state: "queued", step: "request", detail: null,
      retry_next_at: "2026-12-30T07:05:00Z", retry_attempt: 2, retry_limit: 5, retry_code: "MODEL_INVALID_RESPONSE" }) }));
    expect(screen.getByText(/The model's answer could not be used\. Retrying at .+ \(2\/5\)/)).toBeVisible();
    expect(screen.getByText("Waiting to retry")).toBeVisible();
  });
  it("says how many automatic retries a stopped AI run made", () => {
    const stopped = { ...run({ state: "waiting_review", step: "review_required", detail: null,
      error: "The model did not return text observations for this evidence batch. Pending media is kept; no requested tools were executed." }), auto_retries_used: 5 };
    draw(aiSummary({ workflow_status: "ai_needs_you", ai_run: stopped }));
    expect(screen.getByText("Stopped after 5 automatic retries.")).toBeVisible();
    expect(screen.getByText(/^AI stopped/)).toHaveTextContent("The model did not describe the images and audio it was sent.");
  });
});

describe("stage strip with an AI run", () => {
  it("running AI run: finished stages are done and the running stage shows ai_run.detail", () => {
    const summary = aiSummary({ workflow_status: "ai_running", ai_run: run() });
    expect(states(summary)).toEqual(["done", "done", "running", "pending", "pending"]);
    expect(pipelineStages(summary)[2].detail).toContain("AI đang tạo voice · 12/26");
    draw(summary);
    expect(screen.getByText("AI đang tạo voice · 12/26", { selector: "p" })).toBeVisible();
  });
  it("uses the review frontier job as the running stage when one exists", () => {
    const summary = aiSummary({ ai_run: run(), review: { state: "processing", job_kind: "tts", job_state: "running" } });
    expect(states(summary)).toEqual(["done", "done", "done", "running", "pending"]);
    expect(pipelineStages(summary)[3].detail).toContain("AI đang tạo voice · 12/26");
  });
  it("completed AI run with a finished preview job: every stage is done and the last one is named Preview", () => {
    const summary = aiSummary({ workflow_status: "awaiting_approval", ai_run: run({ state: "completed", detail: null }),
      review: { state: "ready", job_kind: "preview_render", job_state: "completed" } });
    expect(states(summary)).toEqual(["done", "done", "done", "done", "done"]);
    expect(pipelineStages(summary)[4].label).toBe("Preview");
  });
  it.each(["queued", "running", "waiting_job"] as const)("keeps Preview running while AI is %s after making the preview", (state) => {
    const summary = aiSummary({
      workflow_status: "ai_running",
      ai_run: run({ state, detail: "Đang hỏi AI" }),
      review: { state: "processing", job_kind: "preview_render", job_state: "completed" },
    });
    expect(states(summary)).toEqual(["done", "done", "done", "done", "running"]);
    expect(pipelineStages(summary)[4].detail).toContain("Đang hỏi AI");
  });
  it("shows an indeterminate Preview ring until the AI finishes its checks", () => {
    const summary = aiSummary({
      workflow_status: "ai_running", ai_run: run({ detail: "Asking AI" }),
      review: { state: "needs_attention", job_kind: "preview_render", job_state: "completed" },
      latest_render: { job_id: "preview1", state: "completed", revision: 1, snapshot_id: null },
    });
    const { rerender } = draw(summary);
    const preview = () => document.querySelector('[data-slot="stage"]:last-child')!;
    expect(preview()).toHaveAttribute("data-state", "running");
    const ring = within(preview() as HTMLElement).getByRole("progressbar", { name: "Preview: Asking AI" });
    expect(ring).not.toHaveAttribute("aria-valuenow");
    rerender(<SourceCard projectId="p1" summary={{ ...summary, workflow_status: "awaiting_approval", ai_run: run({ state: "completed", detail: null }) }} />);
    expect(preview()).toHaveAttribute("data-state", "done");
    expect(screen.queryByRole("progressbar")).toBeNull();
  });
  it("does not hide a running Voice job behind an older completed preview", () => {
    const summary = aiSummary({
      ai_run: run(), review: { state: "processing", job_kind: "tts", job_state: "running" },
      latest_render: { job_id: "old-preview", state: "completed", revision: 1, snapshot_id: null },
    });
    expect(pipelineStages(summary, "running", "completed").map((s) => s.state)).toEqual(["done", "done", "done", "running", "pending"]);
  });
  it.each([
    ["waiting_review", "review"], ["failed", "failed"], ["cancelled", "review"],
  ] as const)("keeps unfinished AI checks visible when the run is %s", (state, expected) => {
    const summary = aiSummary({
      workflow_status: "ai_needs_you", ai_run: run({ state, detail: null }),
      review: { state: "ready", job_kind: "preview_render", job_state: "completed" },
      latest_render: { job_id: "preview1", state: "completed", revision: 1, snapshot_id: null },
    });
    expect(states(summary)).toEqual(["done", "done", "done", "done", expected]);
    expect(pipelineStages(summary)[4].label).toBe("Preview");
  });
  it("does not hide a live preview failure behind the summary's completed render", () => {
    const summary = aiSummary({
      ai_run: run(), review: { state: "ready", job_kind: "tts", job_state: "completed" },
      latest_render: { job_id: "preview1", state: "completed", revision: 1, snapshot_id: null },
    });
    expect(pipelineStages(summary, "completed", "failed")[4].state).toBe("failed");
  });
  it("completed AI run without a preview does not invent done stages", () => {
    const summary = aiSummary({ ai_run: run({ state: "completed", detail: null }) });
    expect(states(summary)).toEqual(["done", "done", "pending", "pending", "pending"]);
  });
  it("completed AI run with no download or extraction evidence marks nothing done", () => {
    const summary = fx.sourceSummary({ source: { source_status: "downloading" }, ai_run: run({ state: "completed", detail: null }) });
    expect(states(summary)).toEqual(["running", "pending", "pending", "pending", "pending"]);
  });
  it("an active run does not start a stage before Download is done", () => {
    const summary = fx.sourceSummary({ source: { source_status: "downloading" }, ai_run: run() });
    expect(states(summary)).toEqual(["running", "pending", "pending", "pending", "pending"]);
    const queued = fx.sourceSummary({ source: { source_status: "queued" }, review: { state: "pending", job_id: null, job_kind: null, job_state: null }, ai_run: run() });
    expect(states(queued)).toEqual(["pending", "pending", "pending", "pending", "pending"]);
  });
  it("paused (needs you) runs do not mark stages running", () => {
    const summary = aiSummary({ workflow_status: "ai_needs_you", ai_run: run({ state: "waiting_review" }) });
    expect(states(summary)).toEqual(["done", "done", "pending", "pending", "pending"]);
  });
});

describe("actions on a video the AI worked on", () => {
  it("hides rerun buttons and offers one Ask AI to revise link to the approval view", () => {
    draw(aiSummary({ workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^(Start|Retry|Review) / })).toBeNull();
    const links = screen.getAllByRole("link", { name: "Ask AI to revise" });
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
  });
  it("with an active run shows no Start/Retry/Review buttons either", () => {
    draw(aiSummary({ workflow_status: "ai_running", ai_run: run() }));
    expect(screen.queryByRole("button", { name: /^(Start|Retry|Review) / })).toBeNull();
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
  });
  it("hides the stale-input restart action, which would queue a manual translate", () => {
    const api = createMockApi();
    renderWithApi(<SourceCard projectId="p1" summary={aiSummary({ ai_run: run({ state: "completed" }), review: { state: "needs_attention", reasons: ["DEPENDENCIES_STALE"] } })} />, api);
    expect(screen.queryByRole("button", { name: "Restart Translation and Voice" })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Ask AI to revise" })).toHaveLength(1);
    expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });
  it("hides Ask AI to revise while the run is active", () => {
    draw(aiSummary({ workflow_status: "ai_running", ai_run: run() }));
    expect(screen.queryByRole("link", { name: "Ask AI to revise" })).toBeNull();
  });
  it("finished stages still open their detail screens", () => {
    draw(aiSummary({ ai_run: run({ state: "completed" }) }));
    const strip = screen.getByRole("list", { name: "Pipeline steps" });
    expect(within(strip).getByRole("button", { name: "Open Subtitles" })).toBeEnabled();
  });
});

describe("card copy and tooltips", () => {
  it("labels the card in Vietnamese", () => {
    const summary = aiSummary({ workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) });
    renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi(), undefined, { locale: "vi" });
    expect(screen.getByRole("link", { name: translateIn("vi", "batch.card.workflowStatus.awaiting_approval") }))
      .toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
    expect(screen.getByRole("list", { name: translateIn("vi", "batch.stages.label") })).toBeVisible();
    expect(document.querySelector('[data-slot="card-status"]')).toHaveTextContent(translateIn("vi", "batch.card.setupStatus.ready_to_start"));
  });
  it("shows an unknown setup or workflow status as received", () => {
    draw(aiSummary({
      setup_status: "archived" as SourceSummaryModel["setup_status"],
      workflow_status: "ai_paused" as SourceSummaryModel["workflow_status"],
    }));
    const card = screen.getByRole("article");
    expect(card.textContent).not.toContain("batch.card.");
    expect(document.querySelector('[data-slot="card-status"]')).toHaveTextContent("archived");
    const workflow = document.querySelector('[data-slot="workflow-status"]');
    expect(workflow).toHaveTextContent("ai_paused");
    expect(workflow).toHaveAttribute("data-tone", "neutral");
  });
  it("puts the review hint in the review action's tooltip and keeps its name", async () => {
    // The same summary as library.test.tsx "opens pending subtitle approval…", where the button is enabled and clicked.
    const summary = fx.sourceSummary({ active_extraction_status: "complete", pending_extraction_id: "e2", review: { state: "needs_attention", reasons: ["EXTRACTION_REPLACEMENT_PENDING"], job_kind: "extract", job_state: "waiting_review" } });
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
    const action = screen.getByRole("button", { name: "Review new subtitles" }); // accessible name = IconButton `label`
    expect(action).toBeEnabled();
    await user.hover(action);
    const tip = await screen.findByRole("tooltip");
    expect(tip).toHaveTextContent("Review new subtitles");
    expect(tip).toHaveTextContent("New subtitles are ready. Click to review and approve them.");
  });
  it("lists every issue in the issue button's tooltip", async () => {
    const summary = fx.sourceSummary({ review: { state: "needs_attention", reasons: ["TTS_OVERFLOW", "PROVIDER_OUTCOME_UNKNOWN"], job_kind: "tts", job_state: "waiting_review" } });
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
    const labels = [attentionLabel("TTS_OVERFLOW"), attentionLabel("PROVIDER_OUTCOME_UNKNOWN")];
    const trigger = screen.getByRole("button", { name: `2 problems: ${labels.join(" ")}` }); // today's name, unchanged
    await user.hover(trigger);
    const tip = await screen.findByRole("tooltip");
    expect(within(tip).getAllByRole("listitem").map((li) => li.textContent)).toEqual(labels);
  });
});

describe("platform label", () => {
  it("shows an unknown platform as received", () => {
    expect(platformLabel("vimeo" as never)).toBe("vimeo");
    expect(platformLabel("youtube")).toBe("YouTube");
    expect(platformLabel("toString" as never)).toBe("toString");
    expect(platformLabel("douyin")).toBe("Douyin");
  });
});

describe("opening a video from its card", () => {
  function CurrentPath() { return <output data-testid="current-path">{useLocation().pathname}</output>; }
  const show = () => renderWithApi(<><SourceCard projectId="p1" summary={aiSummary()} /><CurrentPath /></>, createMockApi());
  it("opens from any spot that is not a control", async () => {
    const { user } = show();
    await user.click(document.querySelector('[data-slot="card-status"]')!);
    expect(screen.getByTestId("current-path")).toHaveTextContent("/projects/p1/sources/s1");
  });
  it("stays on the page when a step is clicked", async () => {
    const { user } = show();
    const before = screen.getByTestId("current-path").textContent;
    await user.click(document.querySelectorAll('[data-slot="stage"]')[4]);
    expect(screen.getByTestId("current-path").textContent).toBe(before);
  });
});

describe("deleting a video from its card", () => {
  const PATH = "/sources/s1?delete_files=true";
  async function openDialog(api = createMockApi(), onChanged = vi.fn()) {
    const view = renderWithApi(<SourceCard projectId="p1" summary={aiSummary()} onChanged={onChanged} />, api);
    await view.user.click(screen.getByRole("button", { name: /^delete video/i }));
    return { ...view, api, onChanged, dialog: await screen.findByRole("alertdialog") };
  }
  it("shows the failure inside the dialog and keeps it open", async () => {
    const api = createMockApi().fail("DELETE", PATH, { status: 409, code: "PROJECT_BUSY", message: "Cancel running and queued jobs first." });
    const { user, dialog, onChanged } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    expect(await within(dialog).findByText(/Cancel running and queued jobs first\./)).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Delete video" })).toBeEnabled();
    expect(onChanged).not.toHaveBeenCalled();
  });
  it("clears the previous error when the dialog is opened again", async () => {
    const api = createMockApi().fail("DELETE", PATH, { status: 409, code: "PROJECT_BUSY", message: "Cancel running and queued jobs first." });
    const { user, dialog } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    await within(dialog).findByText(/Cancel running and queued jobs first\./);
    await user.click(within(dialog).getByRole("button", { name: /cancel/i }));
    await user.click(screen.getByRole("button", { name: /^delete video/i }));
    const again = await screen.findByRole("alertdialog");
    expect(within(again).queryByText(/Cancel running and queued jobs first\./)).toBeNull();
  });
  it("shows a deleting label and ignores a second click while the request is in flight", async () => {
    const api = createMockApi();
    const pending = api.defer("DELETE", PATH);
    const { user, dialog, onChanged } = await openDialog(api);
    const confirm = within(dialog).getByRole("button", { name: "Delete video" });
    await user.click(confirm);
    expect(await within(dialog).findByRole("button", { name: translateIn("en", "common.screens.deleting") })).toBeDisabled();
    confirm.click();
    expect(api.calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
    pending.resolve({ deleted: true, cleanup_pending: false });
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  });
  it("shows a progress row and swaps Cancel for Run in background while deleting", async () => {
    const api = createMockApi();
    const pending = api.defer("DELETE", PATH);
    const { user, dialog } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    expect(await within(dialog).findByRole("status")).toHaveTextContent(translateIn("en", "projects.delete.progress"));
    const footer = dialog.querySelector('[data-slot="alert-dialog-footer"]') as HTMLElement;
    expect(within(footer).getByRole("button", { name: translateIn("en", "common.confirm.runInBackground") })).toBeEnabled();
    expect(within(footer).getByText(translateIn("en", "projects.delete.backgroundHint"))).toBeVisible();
    expect(within(dialog).queryByRole("button", { name: "Cancel" })).toBeNull();
    // The old full-width button in the body is gone: Run in background is only in the footer.
    expect(within(dialog).getAllByRole("button", { name: translateIn("en", "common.confirm.runInBackground") })).toHaveLength(1);
    pending.resolve({ deleted: true, cleanup_pending: false });
    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });
  it("ends the pending state on a blocked delete, shows the alert and lets the user retry", async () => {
    const api = createMockApi().fail("DELETE", PATH, { status: 409, code: "PROJECT_BUSY", message: "Cancel running and queued jobs first." });
    const { user, dialog, onChanged } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent(translateIn("en", "projects.delete.errorTitle"));
    expect(alert).toHaveTextContent("Cancel running and queued jobs first.");
    expect(alert).toHaveTextContent(translateIn("en", "batch.card.deleteVideoBusy"));
    expect(within(dialog).queryByRole("status")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(within(dialog).getByRole("button", { name: "Delete video" })).toBeEnabled();
    api.on("DELETE", PATH, { deleted: true, cleanup_pending: false });
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onChanged).toHaveBeenCalledTimes(1);
  });
  it("closes on Escape while deleting and keeps the delete running", async () => {
    const api = createMockApi();
    const pending = api.defer("DELETE", PATH);
    const { user, dialog, onChanged } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    await within(dialog).findByRole("status");
    await user.keyboard("{Escape}");
    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    pending.resolve({ deleted: true, cleanup_pending: false });
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  });
  it("lets the delete continue in the background and still refreshes when it finishes", async () => {
    const api = createMockApi();
    const pending = api.defer("DELETE", PATH);
    const { user, dialog, onChanged } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    await user.click(await within(dialog).findByRole("button", { name: translateIn("en", "common.confirm.runInBackground") }));
    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onChanged).not.toHaveBeenCalled();
    pending.resolve({ deleted: true, cleanup_pending: false });
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    expect(api.calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });
  it("tells the user once when a delete left to run in the background fails", async () => {
    const api = createMockApi();
    const pending = api.defer("DELETE", PATH);
    const onChanged = vi.fn();
    const { user } = renderWithApi(<><SourceCard projectId="p1" summary={aiSummary()} onChanged={onChanged} /><ToastViewport /></>, api);
    await user.click(screen.getByRole("button", { name: /^delete video/i }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    await user.click(await within(dialog).findByRole("button", { name: translateIn("en", "common.confirm.runInBackground") }));
    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    pending.reject(apiError({ status: 409, code: "PROJECT_BUSY", message: "Cancel running and queued jobs first." }));
    expect(await screen.findAllByText(/Cancel running and queued jobs first\./)).toHaveLength(1);
    expect(onChanged).not.toHaveBeenCalled();
  });
  it("closes the dialog and refreshes the batch on success", async () => {
    const api = createMockApi().on("DELETE", PATH, { deleted: true, cleanup_pending: false });
    const { user, dialog, onChanged } = await openDialog(api);
    await user.click(within(dialog).getByRole("button", { name: "Delete video" }));
    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(api.calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual([PATH]);
  });
});

describe("remaking the thumbnail from the video", () => {
  const PATH = "/sources/s1/thumbnail/regenerate";
  it("is offered for a downloaded video with a thumbnail and asks the engine for a frame", async () => {
    const summary = aiSummary({ thumbnail_artifact_id: "t1" });
    const api = createMockApi().on("POST", PATH, summary);
    const onChanged = vi.fn();
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} onChanged={onChanged} />, api);
    await user.click(screen.getByRole("button", { name: translateIn("en", "batch.card.remakeThumbnail") }));
    expect(api.calls.some((c) => c.method === "POST" && c.path === PATH && c.projectId === "p1")).toBe(true);
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalled());
  });
  it("is hidden while the video has no thumbnail", () => {
    draw(aiSummary({ thumbnail_artifact_id: null }));
    expect(screen.queryByRole("button", { name: translateIn("en", "batch.card.remakeThumbnail") })).toBeNull();
  });
  it("shows the engine's failure", async () => {
    const api = createMockApi().fail("POST", PATH, { status: 500, code: "MEDIA_TRANSCODE_FAILED", message: "Could not make a thumbnail from this video" });
    const { user } = renderWithApi(<><SourceCard projectId="p1" summary={aiSummary({ thumbnail_artifact_id: "t1" })} /><ToastViewport /></>, api);
    await user.click(screen.getByRole("button", { name: translateIn("en", "batch.card.remakeThumbnail") }));
    expect(await screen.findByText(/Could not make a thumbnail from this video/)).toBeInTheDocument();
  });
});

describe("pausing the AI from the card", () => {
  it("cancels the running AI run so the video can be edited", async () => {
    const summary = aiSummary({ ai_run: run({ id: "r9", state: "running" }) });
    const api = createMockApi().on("POST", "/ai-runs/r9/cancel", {});
    const onChanged = vi.fn();
    const { user } = renderWithApi(<SourceCard projectId="p1" summary={summary} onChanged={onChanged} />, api);
    await user.click(screen.getByRole("button", { name: translateIn("en", "studio.ai.pause") }));
    expect(api.calls.some((c) => c.method === "POST" && c.path.startsWith("/ai-runs/r9/cancel"))).toBe(true);
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalled());
  });
  it("is not offered when no AI run is active", () => {
    draw(aiSummary({ ai_run: run({ state: "completed" }) }));
    expect(screen.queryByRole("button", { name: translateIn("en", "studio.ai.pause") })).toBeNull();
  });
});
