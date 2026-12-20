import { beforeEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import { SourceCard } from "@/features/sources/SourceCard";
import { pipelineStages } from "@/features/sources/pipeline-stages";
import type { SourceSummaryModel, WorkflowMode } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

type Run = NonNullable<SourceSummaryModel["ai_run"]>;
const run = (o: Partial<Run> = {}): Run => ({ id: "r1", mode: "ai_auto", state: "running", step: "tool", detail: "AI đang tạo voice · 12/26", turn_count: 7, max_turns: 40, ...o });
const aiSummary = (mode: WorkflowMode, o: Parameters<typeof fx.sourceSummary>[0] = {}) =>
  fx.sourceSummary({ effective_workflow_mode: mode, workflow_mode: mode, active_extraction_status: "complete", ...o });
const draw = (summary: SourceSummaryModel) => renderWithApi(<SourceCard projectId="p1" summary={summary} />, createMockApi());
const states = (summary: SourceSummaryModel) => pipelineStages(summary).map((s) => s.state);

describe("mode pill on the video card", () => {
  it.each([
    ["manual", "Manual", "tone-neutral", "Code chạy OCR → dịch → voice. Bạn tự duyệt."],
    ["ai_review", "AI review", "tone-info", "Code làm nháp, AI sửa và kiểm tra, dừng ở preview."],
    ["ai_auto", "AI auto", "tone-accent", "AI làm từ đầu, dừng ở preview chờ bạn duyệt."],
  ] as const)("shows %s with its tone and description", (mode, label, tone, help) => {
    draw(aiSummary(mode));
    const pill = screen.getByText(label, { selector: ".mode-pill" });
    expect(pill).toHaveClass("tone-pill", tone);
    expect(pill).toHaveAccessibleDescription(help);
  });
  it("uses the effective mode when the video follows the default", () => {
    draw(fx.sourceSummary({ workflow_mode: null, effective_workflow_mode: "ai_review" }));
    expect(screen.getByText("AI review", { selector: ".mode-pill" })).toBeVisible();
  });
});

describe("workflow status pill", () => {
  it("is absent for none", () => {
    draw(aiSummary("ai_auto", { workflow_status: "none" }));
    expect(document.querySelector(".workflow-status-pill")).toBeNull();
  });
  it.each([
    ["ai_running", "AI đang chạy"], ["ai_needs_you", "AI cần bạn"],
  ] as const)("shows %s", (status, label) => {
    draw(aiSummary("ai_auto", { workflow_status: status, ai_run: run() }));
    expect(screen.getByText(label, { selector: ".workflow-status-pill" })).toBeVisible();
  });
  it("opens the approval view from Chờ duyệt", () => {
    draw(aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(screen.getByRole("link", { name: "Chờ duyệt" })).toHaveAttribute("href", "/projects/p1/sources/s1/editor?view=approve");
  });
  it("links Cần cấu hình AI to Settings → Workflow", () => {
    draw(aiSummary("ai_auto", { workflow_status: "ai_config_missing" }));
    expect(screen.getByRole("link", { name: "Cần cấu hình AI" })).toHaveAttribute("href", "/settings?section=workflow");
  });
});

describe("stage strip with an AI run", () => {
  it("running AI run: finished stages are done and the running stage shows ai_run.detail", () => {
    const summary = aiSummary("ai_auto", { workflow_status: "ai_running", ai_run: run() });
    expect(states(summary)).toEqual(["done", "done", "running", "pending", "pending"]);
    expect(pipelineStages(summary)[2].detail).toContain("AI đang tạo voice · 12/26");
    draw(summary);
    expect(screen.getByText("AI đang tạo voice · 12/26", { selector: ".ai-run-detail" })).toBeVisible();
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
    expect(screen.queryByRole("link", { name: "Yêu cầu AI sửa" })).toBeNull();
  });
  it("ai_auto hides rerun buttons and offers one Yêu cầu AI sửa link to the approval view", () => {
    draw(aiSummary("ai_auto", { workflow_status: "awaiting_approval", ai_run: run({ state: "completed" }) }));
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^(Start|Retry|Review) / })).toBeNull();
    const links = screen.getAllByRole("link", { name: "Yêu cầu AI sửa" });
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
    expect(screen.getAllByRole("link", { name: "Yêu cầu AI sửa" })).toHaveLength(1);
    expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });
  it("manual still offers the stale-input restart action", () => {
    draw(fx.sourceSummary({ review: { state: "needs_attention", reasons: ["DEPENDENCIES_STALE"] } }));
    expect(screen.getByRole("button", { name: "Restart Translation and Voice" })).toBeVisible();
  });
  it("ai_review also hides rerun buttons", () => {
    draw(aiSummary("ai_review", { ai_run: run({ mode: "ai_review", state: "completed" }) }));
    expect(screen.queryByRole("button", { name: "Regenerate subtitles" })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Yêu cầu AI sửa" })).toHaveLength(1);
  });
  it("hides Yêu cầu AI sửa while the run is active", () => {
    draw(aiSummary("ai_auto", { workflow_status: "ai_running", ai_run: run() }));
    expect(screen.queryByRole("link", { name: "Yêu cầu AI sửa" })).toBeNull();
  });
  it("finished stages still open their detail screens", () => {
    draw(aiSummary("ai_auto", { ai_run: run({ state: "completed" }) }));
    const strip = screen.getByRole("list", { name: "Pipeline steps" });
    expect(within(strip).getByRole("button", { name: "Open Subtitles" })).toBeEnabled();
  });
});
