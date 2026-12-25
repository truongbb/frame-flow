import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Navigate, Route, Routes, useNavigate } from "react-router";
import { ApiError } from "@/lib/api/errors";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { WORKFLOW_MODES } from "@/features/settings/workflow-modes";
import { StudioRoute } from "@/features/studio/StudioRoute";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import type { SetupStatus, SourceDetail, SourceWorkflowPut, WorkflowMode } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { renderWithApi } from "../../support/render-with-api";
import type { MockApi } from "../../support/mock-api";
import { fx, type DeepPartial } from "../../support/fixtures";
import { fixtureEditorState, fixturePlayablePreview } from "../editor/fixtures";
import { aiRun, connection } from "../ai/fixtures";
import { openExport, renderStudio, studioApi } from "./support";

vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));

/** The connection, project and job stores outlive a render: reset them before each studio this file opens. */
function resetStores() { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); }
beforeEach(() => { localStorage.clear(); resetStores(); });

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.12 };

/** The studio's engine for s1 as an AI panel sees it: the video's workflow mode and note, Settings' default mode, and one AI connection. */
function modeApi(o: { mode: WorkflowMode | null; effective: WorkflowMode; box?: typeof BOX | null; aiRun?: boolean; note?: string | null;
  setup?: SetupStatus; defaultMode?: WorkflowMode; detail?: DeepPartial<SourceDetail> }): MockApi {
  const api = studioApi({
    setupStatus: o.setup ?? "needs_setup",
    editor: { render_spec: { ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: o.box ?? null } },
    detail: {
      workflow_mode: o.mode, effective_workflow_mode: o.effective, workflow_note: o.note ?? null,
      ai_run: o.aiRun ? { id: "r1", mode: o.effective, state: "waiting_review", step: "preview", detail: null, turn_count: 3, max_turns: 40 } : null,
      ...o.detail,
    },
  });
  return api
    .on("GET", AI_CONNECTIONS, { connections: [connection({ key_present: true })] })
    .on("GET", "/settings/workflow", { default_mode: o.defaultMode ?? "manual", ai_connection_id: "connection-1", max_turns: 40, max_repairs: 5 })
    .on("PUT", "/sources/s1/workflow", (b: unknown) => ({ mode: (b as SourceWorkflowPut).mode, effective_mode: o.effective, note: (b as SourceWorkflowPut).note }));
}

const finished = aiRun({
  source_id: "s1", state: "completed", mode: "ai_review", step: "completed",
  issues: [{ type: "audio_review", detail: "Câu 3 bị vội" }],
  changes: [{ tool: "apply_segment_changes" }, { tool: "apply_segment_changes" }],
});
const awaiting = { workflow_mode: "ai_review", effective_workflow_mode: "ai_review", workflow_status: "awaiting_approval", source: { editor_revision: 7 } } as const;

/** A video whose AI run finished and waits for approval, with a rendered preview. */
function approvalApi(): MockApi {
  const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null });
  const preview = fixturePlayablePreview(editor);
  preview.dependencies.preview_render.artifact_id = "prev-art";
  preview.dependencies.voice_track.state = "current";
  return modeApi({ mode: "ai_review", effective: "ai_review", setup: "review", detail: awaiting })
    .on("GET", "/sources/s1/ai-runs", { runs: [finished] })
    .on("GET", "/ai-runs/run-1/changes", { changes: [] })
    .on("GET", "/ai-runs/run-1/summary", { reviews: [{ scope: "preview", outcome: "pass", summary: "Hình và tiếng khớp" }], cues_changed: 3, cues_translated: 12, voice_chosen: "giong-nu.wav" })
    .on("GET", "/sources/s1/preview", preview)
    .on("POST", "/sources/s1/render", { snapshot_id: "snap", job_id: "job-1", job_revision: 1 })
    .on("POST", "/sources/s1/ai-runs/continue", { ...finished, id: "run-2", state: "queued" });
}

const approvalRegion = () => screen.findByRole("region", { name: "Review AI result" });

/** A job of s1 changed state (a run started, paused or finished): the studio re-reads the video. */
function emitStateChanged(app: ReturnType<typeof renderStudio>) {
  expect(app.events.sockets.length).toBeGreaterThan(0);
  act(() => { for (const s of app.events.sockets) s.emit({ project_id: "p1", source_video_id: "s1", event_type: "state_changed", state: "running" }); });
}

describe("AI panel", () => {
  it("shows the mode picker and an explanation in manual mode", async () => {
    renderStudio({ api: modeApi({ mode: "manual", effective: "manual" }), panel: "ai" });
    expect(await screen.findByRole("radio", { name: "Manual" })).toBeChecked();
    expect(screen.getByText("AI is off for this video. Pick an AI mode to let it translate, voice and check the result.")).toBeVisible();
    // Nothing about the AI is set or started here while it is off.
    expect(screen.queryByRole("textbox", { name: "Note for the AI" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Change in Settings" })).toBeNull();
    expect(screen.queryByRole("region", { name: "AI-chosen settings" })).toBeNull();
  });

  it("leads to Review video only while the AI awaits approval", async () => {
    const shown = renderStudio({ api: approvalApi(), panel: "ai" });
    const ready = await screen.findByRole("note");
    // It sits above everything else in the panel.
    const mode = screen.getByRole("radiogroup", { name: "Mode" });
    expect(ready.compareDocumentPosition(mode) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await shown.user.click(within(ready).getByRole("button", { name: "Review video" }));
    expect(await approvalRegion()).toBeVisible();
    expect(shown.location()).toBe("/projects/p1/sources/s1?panel=review");
    shown.unmount();
    resetStores();

    const manual = renderStudio({ api: modeApi({ mode: "manual", effective: "manual", detail: { workflow_status: "awaiting_approval" } }), panel: "ai" });
    await screen.findByRole("radio", { name: "Manual" });
    expect(screen.queryByRole("note")).toBeNull();
    expect(screen.queryByRole("button", { name: "Review video" })).toBeNull();
    manual.unmount();
    resetStores();

    renderStudio({ api: modeApi({ mode: "ai_review", effective: "ai_review", detail: { workflow_status: "none" } }), panel: "ai" });
    await screen.findByRole("radio", { name: "AI review" });
    expect(screen.queryByRole("note")).toBeNull();
    expect(screen.queryByRole("button", { name: "Review video" })).toBeNull();
  });

  it("a Vietnamese approval keeps today's copy", async () => {
    renderStudio({ api: approvalApi(), panel: "review", locale: "vi" });
    expect(await screen.findByRole("heading", { name: "Duyệt kết quả AI" })).toBeVisible();
    const approval = screen.getByRole("region", { name: "Duyệt kết quả AI" });
    expect(await within(approval).findByText(/Thay đổi của AI: 3 câu/)).toBeVisible();
    expect(within(approval).getByRole("button", { name: "Yêu cầu AI sửa tiếp" })).toBeInTheDocument();
    expect(within(approval).getByLabelText("Ghi chú cho AI")).toBeInTheDocument();
    expect(within(approval).getByText("Lần chạy: Hoàn tất (completed)")).toBeVisible();
  });
});

describe("approval state (approval-page.test.tsx)", () => {
  it("approval shows summary and renders final", async () => {
    const api = approvalApi();
    const { user } = renderStudio({ api, panel: "review" });
    const approval = await approvalRegion();
    expect(await within(approval).findByText(/Câu 3 bị vội/)).toBeVisible();
    // The summary loads after the runs: wait for it instead of reading it synchronously.
    expect(await within(approval).findByText(/AI changed 3 lines/)).toBeVisible();
    expect(within(approval).getByText(/Translated: 12 lines/)).toBeVisible();
    expect(within(approval).getByText(/Chosen voice: giong-nu.wav/)).toBeVisible();
    expect(await within(approval).findByText("Hình và tiếng khớp")).toBeVisible();
    expect(within(approval).getByTestId("approval-preview")).toHaveAttribute("src", "asset://thumb-prev-art");
    await user.click(within(approval).getByRole("button", { name: "Render final" }));
    expect(api.calls.find((c) => c.path === "/sources/s1/render")).toMatchObject({
      method: "POST", projectId: "p1", body: { expected_editor_revision: 7, voice_artifact_ids: null },
    });
    expect(await within(approval).findByText(/render final/i, { selector: "[role=status]" })).toBeVisible();
    // A failed render says why, in place of "queued".
    act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "job-1", kind: "render", state: "failed", revision: 9, error_detail: "Disk is full" })); });
    expect(await within(approval).findByText("Final render failed: Disk is full")).toBeVisible();
    expect(within(approval).queryByText(/render final/i, { selector: "[role=status]" })).toBeNull();
  });

  it("refreshes a running approval page through completion without navigation", async () => {
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null });
    const running = { ...finished, state: "running", step: "request_inflight" } as const;
    const api = approvalApi()
      .on("GET", "/sources/s1", fx.sourceDetail({ ...awaiting, source: { id: "s1" }, setup_status: "review", extraction_config: null, workflow_status: "ai_running" }))
      .on("GET", "/sources/s1/ai-runs", { runs: [running] })
      .on("GET", "/ai-runs/run-1", running)
      .on("GET", "/sources/s1/preview", fixturePlayablePreview(editor));
    const app = renderStudio({ api, panel: "ai" });
    // While the AI runs, the panel follows the run; there is nothing to approve yet.
    expect(await screen.findByText("Running", { selector: "strong" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Review AI result" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Render final" })).toBeNull();

    const preview = fixturePlayablePreview(editor);
    preview.dependencies.preview_render.artifact_id = "finished-preview";
    preview.dependencies.voice_track.state = "current";
    api.on("GET", "/sources/s1", fx.sourceDetail({ ...awaiting, source: { id: "s1", editor_revision: 8 }, setup_status: "review", extraction_config: null }))
      .on("GET", "/sources/s1/ai-runs", { runs: [finished] })
      .on("GET", "/ai-runs/run-1", finished)
      .on("GET", "/sources/s1/preview", preview)
      .on("GET", "/ai-runs/run-1/summary", { reviews: [{ scope: "preview", outcome: "pass", summary: "Latest preview verified" }], cues_changed: 7, cues_translated: 7, voice_chosen: "voice.wav" });

    // The run's job changes state: the studio re-reads the video, so Review video appears without navigation.
    emitStateChanged(app);
    await app.user.click(within(await screen.findByRole("note")).getByRole("button", { name: "Review video" }));
    const approval = await approvalRegion();
    expect(await within(approval).findByText("Run: Completed (completed)")).toBeVisible();   // the run state is translated
    expect(await within(approval).findByText("Latest preview verified")).toBeVisible();
    expect(within(approval).getByTestId("approval-preview")).toHaveAttribute("src", "asset://thumb-finished-preview");
    expect(within(approval).getByRole("button", { name: "Render final" })).toBeEnabled();
  });

  it("Review video plays the rendered preview of a manual video, which the AI panel does not show", async () => {
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null });
    const preview = fixturePlayablePreview(editor);
    preview.dependencies.preview_render = { ...preview.dependencies.preview_render, artifact_id: "manual-preview", state: "current" };
    const api = modeApi({ mode: "manual", effective: "manual", setup: "review" }).on("GET", "/sources/s1/preview", preview);
    const { user } = renderStudio({ api, panel: "audio" });
    await user.click((await openExport(user)).getByRole("menuitem", { name: "Review video" }));
    const dialog = await screen.findByRole("dialog", { name: "Rendered preview" });
    expect(await within(dialog).findByTestId("rendered-preview")).toHaveAttribute("src", "asset://thumb-manual-preview");
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Review video goes to the approval state while the AI result waits for approval", async () => {
    const { user } = renderStudio({ api: approvalApi(), panel: "audio" });
    await user.click((await openExport(user)).getByRole("menuitem", { name: "Review video" }));
    expect(within(await approvalRegion()).getByRole("button", { name: "Render final" })).toBeVisible();
  });

  it("continue posts note and reloads the summary", async () => {
    const api = approvalApi();
    const { user } = renderStudio({ api, panel: "review" });
    const approval = await approvalRegion();
    await within(approval).findByText(/AI changed 3 lines/);
    const summaries = () => api.calls.filter((c) => c.path.endsWith("/summary")).length;
    const before = summaries();
    await user.type(within(approval).getByLabelText("Note for the AI"), "nghe lại câu 3");
    await user.click(within(approval).getByRole("button", { name: "Ask AI to keep fixing" }));
    expect(api.calls.find((c) => c.path === "/sources/s1/ai-runs/continue")).toMatchObject({
      method: "POST", projectId: "p1", body: { note: "nghe lại câu 3" },
    });
    await waitFor(() => expect(summaries()).toBeGreaterThan(before));
  });

  it("summary shows a loading line, never 0 câu, while it loads", async () => {
    const api = approvalApi();
    const pending = api.defer("GET", "/ai-runs/run-1/summary");
    renderStudio({ api, panel: "review" });
    const approval = await approvalRegion();
    expect(await within(approval).findByText("Loading summary…")).toBeVisible();
    expect(within(approval).queryByText(/0 lines/)).not.toBeInTheDocument();
    await act(async () => { pending.resolve({ reviews: [], cues_changed: 3, cues_translated: 12, voice_chosen: null }); });
    expect(await within(approval).findByText(/AI changed 3 lines/)).toBeVisible();
    expect(within(approval).queryByText("Loading summary…")).not.toBeInTheDocument();
  });

  it("summary error shows a retry instead of 0 câu", async () => {
    const api = approvalApi().fail("GET", "/ai-runs/run-1/summary", { status: 500, code: "INTERNAL_ERROR", message: "boom" });
    const { user } = renderStudio({ api, panel: "review" });
    const approval = await approvalRegion();
    expect(await within(approval).findByText(/Could not load the AI summary/)).toBeVisible();
    expect(within(approval).queryByText(/0 lines/)).not.toBeInTheDocument();
    api.on("GET", "/ai-runs/run-1/summary", { reviews: [], cues_changed: 2, cues_translated: 5, voice_chosen: null });
    await user.click(within(approval).getByRole("button", { name: "Retry" }));
    expect(await within(approval).findByText(/AI changed 2 lines/)).toBeVisible();
  });

  it("continue is disabled with a hint while a run is paused or active", async () => {
    const api = approvalApi().on("GET", "/sources/s1/ai-runs", { runs: [{ ...finished, state: "waiting_review" }] });
    renderStudio({ api, panel: "review" });
    const approval = await approvalRegion();
    expect(await within(approval).findByRole("button", { name: "Ask AI to keep fixing" })).toBeDisabled();
    expect(within(approval).getByText(/resume or cancel the current AI run first/i)).toBeVisible();
  });

  it("editor reloads its state when the AI lock clears", async () => {
    // I2: AI render-spec edits keep the editor revision, so the editor must re-read on unlock.
    const api = modeApi({ mode: "ai_review", effective: "ai_review", detail: {
      jobs: [], workflow_status: "ai_running", ai_run: { id: "run-1", mode: "ai_review", state: "running", step: "x", turn_count: 1, max_turns: 40, detail: null },
    } });
    const app = renderStudio({ api, panel: "ai" });
    expect(await screen.findByRole("button", { name: "Pause AI to edit" })).toBeVisible();
    const editorLoads = () => api.calls.filter((c) => c.path === "/sources/s1/editor").length;
    const before = editorLoads();
    // The run finishes; a state change of a job for this video makes the studio re-read it.
    api.on("GET", "/sources/s1", fx.sourceDetail({ source: { id: "s1" }, setup_status: "needs_setup", extraction_config: null, jobs: [],
      workflow_mode: "ai_review", effective_workflow_mode: "ai_review", workflow_status: "awaiting_approval" }));
    emitStateChanged(app);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Pause AI to edit" })).not.toBeInTheDocument());
    await waitFor(() => expect(editorLoads()).toBeGreaterThan(before));
  });

  it("render final waits for a finished run and a rendered preview", async () => {
    const paused = approvalApi().on("GET", "/sources/s1/ai-runs", { runs: [{ ...finished, state: "waiting_review" }] });
    const { unmount } = renderStudio({ api: paused, panel: "review" });
    expect(await within(await approvalRegion()).findByRole("button", { name: "Render final" })).toBeDisabled();
    unmount();
    resetStores();

    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null });
    const noPreview = approvalApi().on("GET", "/sources/s1/preview", fixturePlayablePreview(editor));
    renderStudio({ api: noPreview, panel: "review" });
    const approval = await approvalRegion();
    expect(await within(approval).findByText("No rendered preview yet.")).toBeVisible();
    expect(within(approval).getByRole("button", { name: "Render final" })).toBeDisabled();
    expect(noPreview.calls.filter((c) => c.method === "POST" && c.path === "/sources/s1/render")).toHaveLength(0);
  });
});

describe("mode, note and Start (video-setup-modes.test.tsx)", () => {
  it("Bắt đầu is off while the AI is running this video", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, setup: "failed", detail: {
      workflow_status: "ai_running", ai_run: { id: "r1", mode: "ai_auto", state: "waiting_job", step: "voice", detail: null, turn_count: 3, max_turns: 40 },
    } });
    renderStudio({ api, panel: "ai" });
    expect(await screen.findByRole("radio", { name: "AI auto" })).toBeChecked();
    for (const start of screen.queryAllByRole("button", { name: /^Start/ })) expect(start).toBeDisabled();
  });

  it("switch to manual control sets ai_review", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, aiRun: true, note: "giọng nữ trẻ" });
    const { user } = renderStudio({ api, panel: "regions" });
    const chosen = await screen.findByRole("region", { name: "AI-chosen settings" });
    expect(within(chosen).queryByText("The AI has not chosen anything yet")).not.toBeInTheDocument();
    await user.click(within(chosen).getByRole("button", { name: "Switch to manual control" }));
    await waitFor(() => expect(api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/workflow")).toBeDefined());
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/workflow")!;
    expect(put.body).toEqual({ mode: "ai_review", note: "giọng nữ trẻ" });
  });

  it("manual shows four groups in order", async () => {
    // The four setup groups are the studio's panels now; in manual mode the AI panel adds no AI Start of its own.
    renderStudio({ api: modeApi({ mode: "manual", effective: "manual", box: BOX, setup: "ready_to_start" }), panel: "ai" });
    expect(await screen.findByRole("radio", { name: "Manual" })).toBeChecked();
    const rail = screen.getByRole("toolbar", { name: "Studio panels" });
    expect(within(rail).getAllByRole("button").slice(0, 4).map((b) => b.getAttribute("aria-label")))
      .toEqual(["Regions & masks", "Text style", "Subtitles", "Audio & voice"]);
    expect(screen.queryByRole("region", { name: "AI-chosen settings" })).toBeNull();
  });

  it("ai_review marks Dịch and Giọng as checked by the AI", async () => {
    // What the AI checks in each mode is the mode's own help, read with its radio; ai_review keeps the settings with the user.
    renderStudio({ api: modeApi({ mode: "ai_review", effective: "ai_review", box: BOX, setup: "ready_to_start" }), panel: "ai" });
    const radio = await screen.findByRole("radio", { name: "AI review" });
    expect(radio).toBeChecked();
    expect(radio).toHaveAccessibleDescription(WORKFLOW_MODES.find((m) => m.value === "ai_review")!.help);
    expect(screen.getByRole("button", { name: "Start processing" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "AI-chosen settings" })).toBeNull();
  });

  it("shows the connection and limits from Settings in the one block, with no Start of its own", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, setup: "ready_to_start" })
      .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c0", label: "Other" }), connection({ id: "c1", label: "Gemini", model: "gemini-x", key_present: true })] })
      .on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: "c1", max_turns: 35, max_repairs: 4 });
    renderStudio({ api, panel: "ai" });
    const block = await screen.findByRole("region", { name: "Processing mode" });
    expect(await within(block).findByText("Gemini · gemini-x")).toBeVisible();
    expect(within(block).getByText("Up to 35 turns and 4 repairs")).toBeVisible();
    expect(within(block).getByRole("link", { name: "Change in Settings" })).toHaveAttribute("href", "/settings?section=workflow&show=ai");
    expect(within(block).getAllByRole("textbox")).toEqual([within(block).getByLabelText("Note for the AI")]);
    expect(within(block).queryByRole("button", { name: /Start/ })).toBeNull();
    expect(within(block).queryByRole("note")).toBeNull();
    expect(screen.queryByRole("region", { name: "AI-chosen settings" })).toBeNull();
  });

  it.each([
    ["no connection is chosen", null, {}, "No AI connection is chosen for the workflow.", true],
    ["the connection has no key", "c1", {}, "This connection has no saved API key.", false],
    ["the connection cannot call tools", "c1", { key_present: true, capabilities: { tools: false } }, "The connection probe could not use tool calls.", true],
  ])("says when %s, and Start agrees", async (_, chosen, over, text, blocked) => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, setup: "ready_to_start" })
      .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", ...over })] })
      .on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: chosen, max_turns: 40, max_repairs: 5 });
    renderStudio({ api, panel: "ai" });
    expect(await screen.findByText(text)).toBeVisible();
    const start = screen.getByRole("button", { name: "Start processing" });
    await waitFor(() => { if (blocked) expect(start).toBeDisabled(); else expect(start).toBeEnabled(); });
  });

  it("Start reads the AI setup again, and starts nothing while it cannot be read", async () => {
    const settings = { default_mode: "manual", ai_connection_id: "connection-1", max_turns: 40, max_repairs: 5 };
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, setup: "ready_to_start" })
      .on("GET", "/settings/workflow", () => { throw new ApiError("down", { status: 500, code: "INTERNAL_ERROR" }); })
      .on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const starts = () => api.calls.filter((c) => c.method === "POST" && c.path === "/sources/s1/start");
    const { user } = renderStudio({ api, panel: "audio" });
    const start = await screen.findByRole("button", { name: "Start processing" });
    await user.click(start);
    expect(await screen.findByText(/AI settings could not be read/)).toBeInTheDocument();
    expect(starts()).toHaveLength(0);
    // The connection was removed in the meantime: still nothing starts, and the button says why.
    api.on("GET", "/settings/workflow", { ...settings, ai_connection_id: null });
    await user.click(start);
    await waitFor(() => expect(start).toBeDisabled());
    expect(starts()).toHaveLength(0);
  });

  it("Start works again once the AI setup can be read", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX, setup: "ready_to_start" })
      .on("GET", "/settings/workflow", () => { throw new ApiError("down", { status: 500, code: "INTERNAL_ERROR" }); })
      .on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const { user } = renderStudio({ api, panel: "audio" });
    const start = await screen.findByRole("button", { name: "Start processing" });
    api.on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: "connection-1", max_turns: 40, max_repairs: 5 });
    await user.click(start);
    await waitFor(() => expect(api.calls.some((c) => c.method === "POST" && c.path === "/sources/s1/start")).toBe(true));
  });

  it("shows a failure to read the workflow settings, with a retry", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: BOX })
      .on("GET", "/settings/workflow", () => { throw new ApiError("Settings are unreadable", { status: 500, code: "INTERNAL_ERROR" }); });
    const { user } = renderStudio({ api, panel: "ai" });
    const block = await screen.findByRole("region", { name: "Processing mode" });
    const retry = await within(block).findByRole("button", { name: /retry|try again/i });
    api.on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: "connection-1", max_turns: 40, max_repairs: 5 });
    await user.click(retry);
    expect(await within(block).findByText("Up to 40 turns and 5 repairs")).toBeVisible();
  });

  it("names the Settings default when the video does not override it", async () => {
    renderStudio({ api: modeApi({ mode: null, effective: "ai_auto", defaultMode: "ai_auto" }), panel: "ai" });
    expect(await screen.findByRole("radio", { name: "AI auto" })).toBeChecked();
    expect(screen.getByText("Follows the default (AI auto)", { selector: ":not(option)" })).toBeInTheDocument();
  });

  it("changes the mode from the top bar, and back to the default", async () => {
    const api = modeApi({ mode: "manual", effective: "manual", note: "giữ tên" });
    const { user } = renderStudio({ api, panel: "audio" });
    const select = await screen.findByRole("combobox", { name: "Processing mode" });
    expect(select).toHaveValue("manual");
    const put = () => api.calls.filter((c) => c.method === "PUT" && c.path === "/sources/s1/workflow").at(-1)?.body;
    await user.selectOptions(select, "ai_auto");
    await waitFor(() => expect(put()).toEqual({ mode: "ai_auto", note: "giữ tên" }));
    await waitFor(() => expect(select).toBeEnabled());
    await user.selectOptions(select, "");
    await waitFor(() => expect(put()).toEqual({ mode: null, note: "giữ tên" }));
  });

  it("saves an edited AI note before Start", async () => {
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, note: "cũ" }).on("POST", "/sources/s1/start", { started: true, job_ids: [], ai_run_id: "r1" });
    const { user } = renderStudio({ api, panel: "ai" });
    const note = await screen.findByLabelText("Note for the AI");
    await user.clear(note);
    await user.type(note, "giọng nữ trẻ");
    await user.click(screen.getByRole("button", { name: "Start processing" }));
    await screen.findByText(/Started: the AI will work/);
    const put = api.calls.findIndex((c) => c.method === "PUT" && c.path === "/sources/s1/workflow");
    const start = api.calls.findIndex((c) => c.method === "POST" && c.path === "/sources/s1/start");
    expect(put).toBeGreaterThanOrEqual(0);
    expect(put).toBeLessThan(start);
    expect(api.calls[put].body).toEqual({ mode: "ai_auto", note: "giọng nữ trẻ" });
  });

  it("Dùng mặc định clears the video's own mode and keeps the note", async () => {
    const api = modeApi({ mode: "ai_review", effective: "ai_review", box: BOX, note: "giữ tên riêng", defaultMode: "manual" });
    const { user } = renderStudio({ api, panel: "ai" });
    await user.click(await screen.findByRole("button", { name: "Use the default" }));
    await waitFor(() => expect(api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/workflow")).toBeDefined());
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/workflow")!;
    expect(put.body).toEqual({ mode: null, note: "giữ tên riêng" });
  });

  it("an unsaved AI note does not follow the user to another video", async () => {
    // The studio route element is reused when only :sourceId changes; StudioRoute keys the studio by the source.
    const api = modeApi({ mode: "ai_auto", effective: "ai_auto", box: null, note: null });
    const editor2 = fixtureEditorState({ source_id: "s2", project_id: "p1", editor_revision: 4, active_extraction_id: null });
    api.on("GET", "/sources/s2", fx.sourceDetail({ source: { id: "s2" }, setup_status: "needs_setup", extraction_config: null,
      workflow_mode: "ai_auto", effective_workflow_mode: "ai_auto", workflow_note: "ghi chú của video 2" }))
      .on("GET", "/sources/s2/editor", editor2)
      .on("GET", "/sources/s2/preview", fixturePlayablePreview(editor2))
      .on("GET", "/sources/s2/ai-runs", { runs: [] });
    useProjectStore.setState({ current: fx.project() } as never);
    function NextVideo() {
      const navigate = useNavigate();
      return <button type="button" onClick={() => void navigate("/projects/p1/sources/s2?panel=ai")}>Video tiếp</button>;
    }
    const { user } = renderWithApi(<Routes>
      <Route path="/" element={<Navigate to="/projects/p1/sources/s1?panel=ai" replace />} />
      <Route path="/projects/:projectId/sources/:sourceId" element={<><NextVideo /><StudioRoute /></>} />
    </Routes>, api);
    await user.type(await screen.findByLabelText("Note for the AI"), "chỉ cho video 1");
    await user.click(screen.getByRole("button", { name: "Video tiếp" }));
    await user.click(await screen.findByRole("button", { name: "Discard" }));                    // the unsaved-changes guard asks first
    await waitFor(() => expect(screen.getByLabelText("Note for the AI")).toHaveValue("ghi chú của video 2"));
    expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
  });
});

describe("AI run in the studio (ai-run-panel.test.tsx)", () => {
  const sourceRuns = "/sources/s1/ai-runs";
  const runPath = "/ai-runs/run-1";
  const paused = aiRun({ state: "waiting_review", step: "quality_gate", turn_count: 4, repair_count: 1,
    issues: [{ code: "audio_review_unavailable", message: "Listen to the preview." }], changes: [{ tool: "apply_segment_changes", applied_revision: 5 }] });
  const lockedDetail = (runId: string, mode: WorkflowMode) => fx.sourceDetail({
    source: { id: "s1" }, setup_status: "processing", extraction_config: null, jobs: [], workflow_mode: mode, effective_workflow_mode: mode,
    workflow_status: "ai_running", ai_run: { id: runId, mode, state: "running", step: "translate", detail: null, turn_count: 1, max_turns: 40 },
  });

  it("a run started with Start shows up in the AI run, with Cancel run", async () => {
    const started = aiRun({ source_id: "s1", mode: "ai_review", state: "running", step: "translate" });
    const api = modeApi({ mode: "ai_review", effective: "ai_review", box: BOX, setup: "ready_to_start" })
      .on("GET", `${runPath}/changes`, { changes: [] })
      .on("GET", runPath, started)
      .on("POST", "/sources/s1/start", () => {
        // The engine creates the run with the start; the video's newest run is now this one.
        api.on("GET", "/sources/s1", lockedDetail("run-1", "ai_review")).on("GET", sourceRuns, { runs: [started] });
        return { started: true, job_ids: [], ai_run_id: "run-1" };
      });
    const { user } = renderStudio({ api, panel: "ai" });
    await screen.findByRole("radio", { name: "AI review" });
    expect(screen.queryByRole("region", { name: "AI Workflow" })).toBeNull();          // no run yet: nothing to follow
    await user.click(screen.getByRole("button", { name: "Start processing" }));
    expect(await within(await screen.findByRole("region", { name: "AI Workflow" })).findByRole("button", { name: "Cancel run" })).toBeEnabled();
    expect(screen.getByText("Running", { selector: "strong" })).toBeVisible();
  });

  it("a run continued from the approval state shows up in the AI run, with Cancel run", async () => {
    const continued = aiRun({ id: "run-2", source_id: "s1", mode: "ai_review", state: "running", step: "translate" });
    const api = approvalApi()
      .on("GET", "/ai-runs/run-2", continued)
      .on("GET", "/ai-runs/run-2/changes", { changes: [] })
      .on("POST", "/sources/s1/ai-runs/continue", () => {
        api.on("GET", "/sources/s1", lockedDetail("run-2", "ai_review")).on("GET", sourceRuns, { runs: [continued, finished] });
        return continued;
      });
    const { user } = renderStudio({ api, panel: "review" });
    const approval = await approvalRegion();
    await within(approval).findByText(/AI changed 3 lines/);
    expect(screen.queryByRole("button", { name: "Cancel run" })).toBeNull();
    await user.click(within(approval).getByRole("button", { name: "Ask AI to keep fixing" }));
    expect(await within(await screen.findByRole("region", { name: "AI Workflow" })).findByRole("button", { name: "Cancel run" })).toBeEnabled();
    // The video is the AI's again: nothing to approve until the run ends.
    await waitFor(() => expect(screen.queryByRole("region", { name: "Review AI result" })).toBeNull());
  });

  it("Cancel run stays usable while the AI holds the video", async () => {
    const running = aiRun({ source_id: "s1", mode: "ai_review", state: "running", step: "translate" });
    const api = modeApi({ mode: "ai_review", effective: "ai_review", box: BOX })
      .on("GET", "/sources/s1", lockedDetail("run-1", "ai_review"))
      .on("GET", sourceRuns, { runs: [running] })
      .on("GET", runPath, running)
      .on("GET", `${runPath}/changes`, { changes: [] })
      .on("POST", `${runPath}/cancel`, { ...running, state: "cancelled" });
    const { user } = renderStudio({ api, panel: "ai" });
    const cancel = await screen.findByRole("button", { name: "Cancel run" });
    expect(screen.getByRole("button", { name: "Pause AI to edit" })).toBeVisible();      // the studio is locked by the run
    expect(cancel).toBeEnabled();
    await user.click(cancel);
    const dialog = await screen.findByRole("alertdialog", { name: "Cancel AI run" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel run" }));
    await waitFor(() => expect(api.calls.find((c) => c.method === "POST" && c.path === `${runPath}/cancel`)).toMatchObject({ projectId: "p1" }));
  });

  it("recovers an existing run and retains a local subtitle edit when its server revision moves", async () => {   // ai-run-panel.test.tsx:72
    const older = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const newer = { ...older, editor_revision: 5 };
    const api = studioApi({ preview: "playable" })
      .on("GET", AI_CONNECTIONS, { connections: [connection()] })
      .on("GET", sourceRuns, { runs: [paused] });
    const { user } = renderStudio({ api, panel: "subtitles" });
    fireEvent.change(await screen.findByLabelText("Source text"), { target: { value: "Local subtitle edit" } });
    api.on("GET", "/sources/s1/editor", newer).on("GET", "/sources/s1/preview", fixturePlayablePreview(newer));
    await user.click(screen.getByRole("button", { name: "AI" }));                       // first visit mounts AIRunPanel
    expect(await screen.findByRole("button", { name: "Resume run" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Start AI workflow" })).toBeNull();
    expect(await screen.findByText(/Resolve the conflict before resuming; your draft is kept\./)).toBeVisible();   // serverAhead → studio.ai.blockedConflict
    await user.click(screen.getByRole("button", { name: "Subtitles" }));
    expect(screen.getByLabelText("Source text")).toHaveValue("Local subtitle edit");
    // No run action and no write. The stage's debounced draft-subtitle preview (POST …/preview/ass, read-only) may run.
    expect(api.calls.filter((c) => c.method === "POST" && c.path !== "/sources/s1/preview/ass").map((c) => c.path)).toEqual([]);
  });

  it("locks the studio and marks the AI as running as soon as a paused run is resumed", async () => {
    const waiting = lockedDetail("run-1", "ai_auto");
    const api = studioApi({ preview: "playable" })
      .on("GET", AI_CONNECTIONS, { connections: [connection()] })
      .on("GET", "/sources/s1", { ...waiting, workflow_status: "ai_needs_you", ai_run: { ...waiting.ai_run, state: "waiting_review" } })
      .on("GET", sourceRuns, { runs: [paused] })
      .on("GET", `${runPath}/changes`, { changes: [] })
      .on("POST", `${runPath}/resume`, () => {
        api.on("GET", "/sources/s1", waiting);
        return aiRun({ state: "queued" });
      });
    const { user } = renderStudio({ api, panel: "ai" });
    const ai = within(await screen.findByRole("toolbar", { name: "Studio panels" })).getByRole("button", { name: "AI" });
    const resume = await screen.findByRole("button", { name: "Resume run" });
    await vi.waitFor(() => expect(resume).toBeEnabled());
    expect(ai.className).not.toContain("motion-safe:animate-pulse");
    await user.click(resume);
    // No job starts while the AI only translates, so nothing else tells the studio.
    await vi.waitFor(() => expect(ai.className).toContain("motion-safe:animate-pulse"));
  });

  it("can save pending subtitle approvals from AI Workflow before resuming with the saved revision", async () => {   // ai-run-panel.test.tsx:115
    const before = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const saved = fixtureEditorState({ project_id: "p1", source_id: "s1", editor_revision: 15 });
    const api = studioApi({ preview: "playable" })
      .on("GET", AI_CONNECTIONS, { connections: [connection()] })
      .on("GET", sourceRuns, { runs: [paused] })
      .on("GET", `${runPath}/changes`, { changes: [] })
      .on("PUT", "/sources/s1/editor", () => {
        api.on("GET", "/sources/s1/editor", saved).on("GET", "/sources/s1/preview", fixturePlayablePreview(saved));
        return { state: saved, id_map: {} };
      })
      .on("POST", `${runPath}/resume`, aiRun({ state: "queued" }));
    const { user } = renderStudio({ api, panel: "ai" });
    await user.click(await screen.findByRole("button", { name: /Approve all/ }));       // the docked timeline
    expect(await screen.findByRole("button", { name: "Resume run" })).toBeDisabled();
    expect(screen.getByText(/have not been saved yet/)).toBeVisible();                   // studio.ai.blockedUnsaved
    await user.click(screen.getByRole("button", { name: "Save changes" }));       // onSaveDraft = studio.saveAll
    const resume = await screen.findByRole("button", { name: "Resume run" });
    await vi.waitFor(() => expect(resume).toBeEnabled());
    await user.click(resume);
    expect(api.calls.find((c) => c.path === `${runPath}/resume`)?.body).toMatchObject({ expected_editor_revision: 15 });
    expect(before.editor_revision).not.toBe(15);                                       // the resume used the saved revision, not the loaded one
  });
});
