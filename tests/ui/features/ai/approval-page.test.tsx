import { act, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EditorPage } from "@/features/editor/EditorPage";
import { ApprovalPage } from "@/features/ai/ApprovalPage";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "../editor/fixtures";
import { aiRun } from "./fixtures";

vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));
beforeEach(() => localStorage.clear());

const finished = aiRun({
  state: "completed", mode: "ai_review", step: "completed",
  issues: [{ type: "audio_review", detail: "Câu 3 bị vội" }],
  changes: [{ tool: "apply_segment_changes" }, { tool: "apply_segment_changes" }],
});

function approvalApi() {
  const editor = fixtureEditorState();
  const preview = fixturePreview(editor);
  preview.dependencies.preview_render.artifact_id = "prev-art";
  return createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ workflow_status: "awaiting_approval", source: { id: "src-1", editor_revision: 7 } }))
    .on("GET", "/sources/src-1/ai-runs", { runs: [finished] })
    .on("GET", "/ai-runs/run-1/summary", { reviews: [{ scope: "preview", outcome: "pass", summary: "Hình và tiếng khớp" }], cues_changed: 3, cues_translated: 12, voice_chosen: "giong-nu.wav" })
    .on("GET", "/sources/src-1/preview", preview)
    .on("POST", "/sources/src-1/render", { snapshot_id: "snap", job_id: "job-1", job_revision: 1 })
    .on("POST", "/sources/src-1/ai-runs/continue", { ...finished, id: "run-2", state: "queued" });
}

it("approval shows summary and renders final", async () => {
  const api = approvalApi();
  const { user } = renderWithApi(<ApprovalPage api={api} projectId="proj-1" sourceId="src-1" />, api);
  expect(await screen.findByText(/Câu 3 bị vội/)).toBeVisible();
  // The summary loads after the runs: wait for it instead of reading it synchronously.
  expect(await screen.findByText(/Thay đổi của AI: 3 câu/)).toBeVisible();
  expect(screen.getByText(/Đã dịch: 12 câu/)).toBeVisible();
  expect(screen.getByText(/Giọng đã chọn: giong-nu.wav/)).toBeVisible();
  expect(await screen.findByText("Hình và tiếng khớp")).toBeVisible();
  expect(screen.getByTestId("approval-preview")).toHaveAttribute("src", "asset://thumb-prev-art");
  await user.click(screen.getByRole("button", { name: "Render final" }));
  expect(api.calls.find((c) => c.path === "/sources/src-1/render")).toMatchObject({
    method: "POST", projectId: "proj-1", body: { expected_editor_revision: 7, voice_artifact_ids: null },
  });
  expect(await screen.findByText(/render final/i, { selector: "[role=status]" })).toBeVisible();
});

it("refreshes a running approval page through completion without navigation", async () => {
  const editor = fixtureEditorState();
  const api = approvalApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ workflow_status: "ai_running" }))
    .on("GET", "/sources/src-1/ai-runs", { runs: [{ ...finished, state: "running", step: "request_inflight" }] })
    .on("GET", "/sources/src-1/preview", fixturePreview(editor));
  renderWithApi(<ApprovalPage api={api} projectId="proj-1" sourceId="src-1" />, api);
  expect(await screen.findByText(/Lần chạy: running/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Render final" })).toBeDisabled();

  const preview = fixturePreview(editor);
  preview.dependencies.preview_render.artifact_id = "finished-preview";
  api.on("GET", "/sources/src-1", fx.sourceDetail({ workflow_status: "awaiting_approval", source: { editor_revision: 8 } }))
    .on("GET", "/sources/src-1/ai-runs", { runs: [finished] })
    .on("GET", "/sources/src-1/preview", preview)
    .on("GET", "/ai-runs/run-1/summary", { reviews: [{ scope: "preview", outcome: "pass", summary: "Latest preview verified" }], cues_changed: 7, cues_translated: 7, voice_chosen: "voice.wav" });

  await waitFor(() => expect(screen.getByText(/Lần chạy: completed/)).toBeVisible(), { timeout: 4000 });
  expect(await screen.findByText("Latest preview verified")).toBeVisible();
  expect(screen.getByTestId("approval-preview")).toHaveAttribute("src", "asset://thumb-finished-preview");
  expect(screen.getByRole("button", { name: "Render final" })).toBeEnabled();
});

it("continue posts note and reloads the summary", async () => {
  const api = approvalApi();
  const { user } = renderWithApi(<ApprovalPage api={api} projectId="proj-1" sourceId="src-1" />, api);
  await screen.findByText(/Thay đổi của AI: 3 câu/);
  const summaries = () => api.calls.filter((c) => c.path.endsWith("/summary")).length;
  const before = summaries();
  await user.type(await screen.findByLabelText("Ghi chú cho AI"), "nghe lại câu 3");
  await user.click(screen.getByRole("button", { name: "Yêu cầu AI sửa tiếp" }));
  expect(api.calls.find((c) => c.path === "/sources/src-1/ai-runs/continue")).toMatchObject({
    method: "POST", projectId: "proj-1", body: { note: "nghe lại câu 3" },
  });
  await waitFor(() => expect(summaries()).toBeGreaterThan(before));
});

it("summary shows a loading line, never 0 câu, while it loads", async () => {
  const api = approvalApi();
  const pending = api.defer("GET", "/ai-runs/run-1/summary");
  renderWithApi(<ApprovalPage api={api} projectId="proj-1" sourceId="src-1" />, api);
  expect(await screen.findByText("Đang tải tóm tắt…")).toBeVisible();
  expect(screen.queryByText(/0 câu/)).not.toBeInTheDocument();
  await act(async () => { pending.resolve({ reviews: [], cues_changed: 3, cues_translated: 12, voice_chosen: null }); });
  expect(await screen.findByText(/Thay đổi của AI: 3 câu/)).toBeVisible();
  expect(screen.queryByText("Đang tải tóm tắt…")).not.toBeInTheDocument();
});

it("summary error shows a retry instead of 0 câu", async () => {
  const api = approvalApi().fail("GET", "/ai-runs/run-1/summary", { status: 500, code: "INTERNAL_ERROR", message: "boom" });
  const { user } = renderWithApi(<ApprovalPage api={api} projectId="proj-1" sourceId="src-1" />, api);
  expect(await screen.findByText(/Không tải được tóm tắt/)).toBeVisible();
  expect(screen.queryByText(/0 câu/)).not.toBeInTheDocument();
  api.on("GET", "/ai-runs/run-1/summary", { reviews: [], cues_changed: 2, cues_translated: 5, voice_chosen: null });
  await user.click(screen.getByRole("button", { name: "Thử lại" }));
  expect(await screen.findByText(/Thay đổi của AI: 2 câu/)).toBeVisible();
});

it("editor read-only while AI runs and pause cancels", async () => {
  const editor = fixtureEditorState();
  const running = aiRun({ state: "running", mode: "ai_review" });
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [], workflow_status: "ai_running", ai_run: { id: "run-1", mode: "ai_review", state: "running", step: "x", turn_count: 1, max_turns: 40, detail: null } }))
    .on("GET", "/sources/src-1/editor", editor)
    .on("GET", "/sources/src-1/preview", fixturePreview(editor))
    .on("POST", "/ai-runs/run-1/cancel", { ...running, state: "cancelled" });
  const { user } = renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  expect(await screen.findByText("AI đang chạy")).toBeVisible();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  expect(screen.getByRole("button", { name: /Generate voice/ })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Tạm dừng AI để sửa" }));
  expect(api.calls.find((c) => c.path === "/ai-runs/run-1/cancel")).toMatchObject({ method: "POST", projectId: "proj-1" });
});

it("continue is disabled with a hint while a run is paused or active", async () => {
  const api = approvalApi().on("GET", "/sources/src-1/ai-runs", { runs: [{ ...finished, state: "waiting_review" }] });
  renderWithApi(<ApprovalPage api={api} projectId="proj-1" sourceId="src-1" />, api);
  expect(await screen.findByRole("button", { name: "Yêu cầu AI sửa tiếp" })).toBeDisabled();
  expect(screen.getByText(/tiếp tục hoặc hủy/)).toBeVisible();
});

it("the AI Workflow tab stays usable while the editor is locked", async () => {
  const editor = fixtureEditorState();
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [], workflow_status: "ai_running", ai_run: { id: "run-1", mode: "ai_review", state: "running", step: "x", turn_count: 1, max_turns: 40, detail: null } }))
    .on("GET", "/sources/src-1/editor", editor)
    .on("GET", "/sources/src-1/preview", fixturePreview(editor));
  renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  expect(await screen.findByRole("tab", { name: "AI Workflow" })).toBeEnabled();
  expect(screen.getByRole("tab", { name: "Overlay" })).toBeEnabled();
});

it("editor reloads its state when the AI lock clears", async () => {
  // I2: AI render-spec edits keep the editor revision, so the editor must re-read on unlock.
  const editor = fixtureEditorState();
  const runningSource = fx.sourceDetail({ jobs: [], workflow_status: "ai_running", ai_run: { id: "run-1", mode: "ai_review", state: "running", step: "x", turn_count: 1, max_turns: 40, detail: null } });
  type Listener = (e: { source_video_id: string | null; state: string }) => void;
  const listeners = new Set<Listener>();
  const events = { subscribe: (cb: Listener) => { listeners.add(cb); return () => { listeners.delete(cb); }; } };
  const api = createMockApi()
    .on("GET", "/sources/src-1", runningSource)
    .on("GET", "/sources/src-1/editor", editor)
    .on("GET", "/sources/src-1/preview", fixturePreview(editor));
  renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={events as never} />, api);
  expect(await screen.findByText("AI đang chạy")).toBeVisible();
  const editorLoads = () => api.calls.filter((c) => c.path === "/sources/src-1/editor").length;
  const before = editorLoads();
  // The run finishes; a (non-terminal) job event makes the page re-read the source.
  api.on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [], workflow_status: "awaiting_approval" }));
  act(() => { for (const cb of listeners) cb({ source_video_id: "src-1", state: "running" }); });
  await waitFor(() => expect(screen.queryByText("AI đang chạy")).not.toBeInTheDocument());
  await waitFor(() => expect(editorLoads()).toBeGreaterThan(before));
});

it("render final waits for a finished run and a rendered preview", async () => {
  const paused = approvalApi().on("GET", "/sources/src-1/ai-runs", { runs: [{ ...finished, state: "waiting_review" }] });
  const { unmount } = renderWithApi(<ApprovalPage api={paused} projectId="proj-1" sourceId="src-1" />, paused);
  expect(await screen.findByRole("button", { name: "Render final" })).toBeDisabled();
  unmount();

  const editor = fixtureEditorState();
  const noPreview = approvalApi().on("GET", "/sources/src-1/preview", fixturePreview(editor));
  renderWithApi(<ApprovalPage api={noPreview} projectId="proj-1" sourceId="src-1" />, noPreview);
  expect(await screen.findByText("Chưa có bản preview đã render.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Render final" })).toBeDisabled();
  expect(noPreview.calls.filter((c) => c.method === "POST" && c.path === "/sources/src-1/render")).toHaveLength(0);
});
