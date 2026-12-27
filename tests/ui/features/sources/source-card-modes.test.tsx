import { beforeEach, describe, expect, it } from "vitest";
import { act, cleanup, screen, within } from "@testing-library/react";
import { useLocation } from "react-router";
import { SourceCard } from "@/features/sources/SourceCard";
import { pipelineStages } from "@/features/sources/pipeline-stages";
import { platformLabel } from "@/features/sources/labels";
import { attentionLabel } from "@/features/jobs/states";
import { setActiveLocale, translateIn } from "@/i18n";
import type { SourceSummaryModel, WorkflowMode } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

type Run = NonNullable<SourceSummaryModel["ai_run"]>;
const run = (o: Partial<Run> = {}): Run => ({ id: "r1", mode: "ai_auto", state: "running", step: "tool", detail: "AI đang tạo voice · 12/26", turn_count: 7, max_turns: 40, error: null, pending: {}, ...o });
const aiSummary = (mode: WorkflowMode, o: Parameters<typeof fx.sourceSummary>[0] = {}) =>
  fx.sourceSummary({ effective_workflow_mode: mode, workflow_mode: mode, active_extraction_status: "complete", ...o });
const draw = (summary: SourceSummaryModel) => renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
const states = (summary: SourceSummaryModel) => pipelineStages(summary).map((s) => s.state);

describe("mode pill on the video card", () => {
  it("blinks while the AI runs, and only then", async () => {
    const pill = () => document.querySelector<HTMLElement>('[data-slot="mode"]')!;
    const blinks = () => pill().innerHTML.includes("motion-safe:animate-pulse");
    const running = draw(aiSummary("ai_auto", { workflow_status: "ai_running", ai_run: run() }));
    expect(blinks()).toBe(true);
    expect(pill()).toHaveAccessibleDescription("The AI is working on this video");
    running.unmount();
    const waiting = draw(aiSummary("ai_auto", { workflow_status: "ai_needs_you", ai_run: run({ state: "waiting_review" }) }));
    expect(blinks()).toBe(false);
    // Its status opens the AI panel, where the run says what it needs.
    expect(screen.getByRole("link", { name: "AI needs you" })).toHaveAttribute("href", "/projects/p1/sources/s1?panel=ai");
    waiting.unmount();
    draw(aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(blinks()).toBe(false);
  });

  it.each([
    ["manual", "Manual", "neutral", "Code runs OCR → translation → voice. You review it yourself."],
    ["ai_review", "AI review", "info", "Code drafts, AI edits and checks, and it stops at the preview."],
    ["ai_auto", "AI auto", "accent", "AI does everything and stops at the preview for your approval."],
  ] as const)("shows %s with its tone and description", async (mode, label, tone, help) => {
    const { user } = draw(aiSummary(mode));
    const pill = document.querySelector('[data-slot="mode"]')!;
    // An icon only: the name is for screen readers and the tooltip.
    expect(pill).toHaveAccessibleName(label);
    expect(pill).toHaveTextContent("");
    expect(pill).toHaveAttribute("data-tone", tone);
    await user.hover(pill);
    expect(await screen.findByRole("tooltip")).toHaveTextContent(`${label}${help}`);
  });
  it("uses the effective mode when the video follows the default", () => {
    draw(fx.sourceSummary({ workflow_mode: null, effective_workflow_mode: "ai_review" }));
    expect(document.querySelector('[data-slot="mode"]')).toHaveAccessibleName("AI review");
  });
  it("shows the mode help in the language the user switches to", async () => {
    const { user } = draw(aiSummary("ai_auto"));
    act(() => setActiveLocale("vi"));
    await user.hover(document.querySelector('[data-slot="mode"]')!);
    expect(await screen.findByRole("tooltip")).toHaveTextContent(translateIn("vi", "settings.workflow.modes.ai_auto.help"));
  });
});

describe("workflow status pill", () => {
  it("is absent for none", () => {
    draw(aiSummary("ai_auto", { workflow_status: "none" }));
    expect(document.querySelector('[data-slot="workflow-status"]')).toBeNull();
  });
  it.each([
    ["ai_running", "AI running", "info"], ["ai_needs_you", "AI needs you", "warn"],
  ] as const)("shows %s", (status, label, tone) => {
    draw(aiSummary("ai_auto", { workflow_status: status, ai_run: run() }));
    const pill = document.querySelector('[data-slot="workflow-status"]');
    expect(pill).toHaveTextContent(label);
    expect(pill).toHaveAttribute("data-tone", tone);
  });
  it("opens the approval view from Awaiting approval", () => {
    draw(aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(screen.getByRole("link", { name: "Awaiting approval" })).toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
  });
  it("says why the AI stopped, and nothing while it runs or in Manual", () => {
    const stopped = run({ state: "failed", step: "failed", detail: null, error: "Could not connect to the API endpoint" });
    draw(aiSummary("ai_auto", { ai_run: stopped }));
    expect(screen.getByText("AI stopped: Could not connect to the AI service.")).toBeInTheDocument();
    cleanup();
    draw(aiSummary("manual", { ai_run: stopped }));
    expect(screen.queryByText(/^AI stopped/)).toBeNull();
  });
  it("says what a paused run has left to check", () => {
    draw(aiSummary("ai_auto", { workflow_status: "ai_needs_you", ai_run: run({ state: "waiting_review", step: "review_required",
      error: "The AI run exhausted its repair limit.", pending: { audio_review_required: 3, preview_review_required: 1 } }) }));
    expect(screen.getByText(/^AI stopped/)).toHaveTextContent(
      "The AI used all of its repairs before finishing. Still missing: the AI has not listened to 3 voice lines; the AI has not checked the preview.");
  });
  it("links AI setup needed to Settings → Workflow", () => {
    draw(aiSummary("ai_auto", { workflow_status: "ai_config_missing" }));
    expect(screen.getByRole("link", { name: "AI setup needed" })).toHaveAttribute("href", "/settings?section=workflow&show=ai");
  });
});

describe("stage strip with an AI run", () => {
  it("running AI run: finished stages are done and the running stage shows ai_run.detail", () => {
    const summary = aiSummary("ai_auto", { workflow_status: "ai_running", ai_run: run() });
    expect(states(summary)).toEqual(["done", "done", "running", "pending", "pending"]);
    expect(pipelineStages(summary)[2].detail).toContain("AI đang tạo voice · 12/26");
    draw(summary);
    expect(screen.getByText("AI đang tạo voice · 12/26", { selector: "p" })).toBeVisible();
  });
  it("uses the review frontier job as the running stage when one exists", () => {
    const summary = aiSummary("ai_auto", { ai_run: run(), review: { state: "processing", job_kind: "tts", job_state: "running" } });
    expect(states(summary)).toEqual(["done", "done", "done", "running", "pending"]);
    expect(pipelineStages(summary)[3].detail).toContain("AI đang tạo voice · 12/26");
  });
  it("completed AI run with a finished preview job: every stage is done and the last one is named Preview", () => {
    const summary = aiSummary("ai_review", { workflow_status: "awaiting_approval", ai_run: run({ mode: "ai_review", state: "completed", detail: null }),
      review: { state: "ready", job_kind: "preview_render", job_state: "completed" } });
    expect(states(summary)).toEqual(["done", "done", "done", "done", "done"]);
    expect(pipelineStages(summary)[4].label).toBe("Preview");
  });
  it.each(["queued", "running", "waiting_job"] as const)("keeps Preview running while AI is %s after making the preview", (state) => {
    const summary = aiSummary("ai_auto", {
      workflow_status: "ai_running",
      ai_run: run({ state, detail: "Đang hỏi AI" }),
      review: { state: "processing", job_kind: "preview_render", job_state: "completed" },
    });
    expect(states(summary)).toEqual(["done", "done", "done", "done", "running"]);
    expect(pipelineStages(summary)[4].detail).toContain("Đang hỏi AI");
  });
  it("shows an indeterminate Preview ring until the AI finishes its checks", () => {
    const summary = aiSummary("ai_auto", {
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
    const summary = aiSummary("ai_auto", {
      ai_run: run(), review: { state: "processing", job_kind: "tts", job_state: "running" },
      latest_render: { job_id: "old-preview", state: "completed", revision: 1, snapshot_id: null },
    });
    expect(pipelineStages(summary, "running", "completed").map((s) => s.state)).toEqual(["done", "done", "done", "running", "pending"]);
  });
  it.each([
    ["waiting_review", "review"], ["failed", "failed"], ["cancelled", "review"],
  ] as const)("keeps unfinished AI checks visible when the run is %s", (state, expected) => {
    const summary = aiSummary("ai_review", {
      workflow_status: "ai_needs_you", ai_run: run({ mode: "ai_review", state, detail: null }),
      review: { state: "ready", job_kind: "preview_render", job_state: "completed" },
      latest_render: { job_id: "preview1", state: "completed", revision: 1, snapshot_id: null },
    });
    expect(states(summary)).toEqual(["done", "done", "done", "done", expected]);
    expect(pipelineStages(summary)[4].label).toBe("Preview");
  });
  it("does not hide a live preview failure behind the summary's completed render", () => {
    const summary = aiSummary("ai_auto", {
      ai_run: run(), review: { state: "ready", job_kind: "tts", job_state: "completed" },
      latest_render: { job_id: "preview1", state: "completed", revision: 1, snapshot_id: null },
    });
    expect(pipelineStages(summary, "completed", "failed")[4].state).toBe("failed");
  });
  it("completed AI run without a preview does not invent done stages", () => {
    const summary = aiSummary("ai_auto", { ai_run: run({ state: "completed", detail: null }) });
    expect(states(summary)).toEqual(["done", "done", "pending", "pending", "pending"]);
  });
  it("completed AI run with no download or extraction evidence marks nothing done", () => {
    const summary = fx.sourceSummary({ effective_workflow_mode: "ai_auto", source: { source_status: "downloading" }, ai_run: run({ state: "completed", detail: null }) });
    expect(states(summary)).toEqual(["running", "pending", "pending", "pending", "pending"]);
  });
  it("an active run does not start a stage before Download is done", () => {
    const summary = fx.sourceSummary({ effective_workflow_mode: "ai_auto", source: { source_status: "downloading" }, ai_run: run() });
    expect(states(summary)).toEqual(["running", "pending", "pending", "pending", "pending"]);
    const queued = fx.sourceSummary({ effective_workflow_mode: "ai_auto", source: { source_status: "queued" }, review: { state: "pending", job_id: null, job_kind: null, job_state: null }, ai_run: run() });
    expect(states(queued)).toEqual(["pending", "pending", "pending", "pending", "pending"]);
  });
  it("manual keeps job-derived stages and the Render label even if a stale ai_run is present", () => {
    const summary = fx.sourceSummary({ effective_workflow_mode: "manual", active_extraction_status: "complete", ai_run: run({ state: "completed" }) });
    expect(states(summary)).toEqual(["done", "done", "pending", "pending", "pending"]);
    expect(pipelineStages(summary)[4].label).toBe("Render");
  });
  it("paused (needs you) runs do not mark stages running", () => {
    const summary = aiSummary("ai_auto", { workflow_status: "ai_needs_you", ai_run: run({ state: "waiting_review" }) });
    expect(states(summary)).toEqual(["done", "done", "pending", "pending", "pending"]);
  });
});

describe("actions in AI modes", () => {
  it("manual keeps Regenerate subtitles and stage start buttons", () => {
    draw(fx.sourceSummary({ active_extraction_status: "complete" }));
    expect(screen.getByRole("button", { name: "Regenerate subtitles" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "Ask AI to revise" })).toBeNull();
  });
  it("ai_auto hides rerun buttons and offers one Ask AI to revise link to the approval view", () => {
    draw(aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^(Start|Retry|Review) / })).toBeNull();
    const links = screen.getAllByRole("link", { name: "Ask AI to revise" });
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
  });
  it("ai_auto with an active run shows no Start/Retry/Review buttons either", () => {
    draw(aiSummary("ai_auto", { workflow_status: "ai_running", ai_run: run() }));
    expect(screen.queryByRole("button", { name: /^(Start|Retry|Review) / })).toBeNull();
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
  });
  it.each(["ai_auto", "ai_review"] as const)("%s hides the stale-input restart action, which would queue a manual translate", (mode) => {
    const api = createMockApi();
    renderWithApi(<SourceCard projectId="p1" summary={aiSummary(mode, { ai_run: run({ state: "completed" }), review: { state: "needs_attention", reasons: ["DEPENDENCIES_STALE"] } })} />, api);
    expect(screen.queryByRole("button", { name: "Restart Translation and Voice" })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Ask AI to revise" })).toHaveLength(1);
    expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });
  it("manual still offers the stale-input restart action", () => {
    draw(fx.sourceSummary({ review: { state: "needs_attention", reasons: ["DEPENDENCIES_STALE"] } }));
    expect(screen.getByRole("button", { name: "Restart Translation and Voice" })).toBeVisible();
  });
  it("ai_review also hides rerun buttons", () => {
    draw(aiSummary("ai_review", { ai_run: run({ mode: "ai_review", state: "completed" }) }));
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Ask AI to revise" })).toHaveLength(1);
  });
  it("hides Ask AI to revise while the run is active", () => {
    draw(aiSummary("ai_auto", { workflow_status: "ai_running", ai_run: run() }));
    expect(screen.queryByRole("link", { name: "Ask AI to revise" })).toBeNull();
  });
  it("finished stages still open their detail screens", () => {
    draw(aiSummary("ai_auto", { ai_run: run({ state: "completed" }) }));
    const strip = screen.getByRole("list", { name: "Pipeline steps" });
    expect(within(strip).getByRole("button", { name: "Open Subtitles" })).toBeEnabled();
  });
});

describe("card copy and tooltips", () => {
  it("labels the card in Vietnamese", () => {
    const summary = aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) });
    renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi(), undefined, { locale: "vi" });
    expect(screen.getByRole("link", { name: translateIn("vi", "batch.card.workflowStatus.awaiting_approval") }))
      .toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
    expect(screen.getByRole("list", { name: translateIn("vi", "batch.stages.label") })).toBeVisible();
    expect(document.querySelector('[data-slot="card-status"]')).toHaveTextContent(translateIn("vi", "batch.card.setupStatus.needs_setup"));
  });
  it("shows an unknown setup or workflow status as received", () => {
    draw(aiSummary("ai_auto", {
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
  const show = () => renderWithApi(<><SourceCard projectId="p1" summary={aiSummary("manual")} /><CurrentPath /></>, createMockApi());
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
