import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EditorPage } from "@/features/editor/EditorPage";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { AIRunPanel } from "@/features/ai/AIRunPanel";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "../editor/fixtures";
import { aiRun, connection } from "./fixtures";

vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));
beforeEach(() => localStorage.clear());

const sourceRuns = "/sources/src-1/ai-runs";
const runPath = "/ai-runs/run-1";
const paused = aiRun({
  state: "waiting_review", step: "quality_gate", turn_count: 4, repair_count: 1,
  issues: [{ code: "audio_review_unavailable", message: "Listen to the preview." }],
  changes: [{ tool: "apply_segment_changes", applied_revision: 5 }],
});

it("starts a scoped run, polls review data, resumes, then cancels", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection({ key_present: true })] })
    .on("GET", sourceRuns, { runs: [] })
    .on("POST", sourceRuns, aiRun())
    .on("GET", runPath, paused)
    .on("POST", `${runPath}/resume`, aiRun({ state: "running", step: "resume" }))
    .on("POST", `${runPath}/cancel`, aiRun({ state: "cancelled" }));
  const refresh = vi.fn();
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={refresh} />, api);
  await user.type(await screen.findByLabelText("Instructions (optional)"), "Review the subtitle timing");
  await user.click(screen.getByRole("button", { name: "Start AI workflow" }));
  expect(api.calls.find((c) => c.method === "POST" && c.path === sourceRuns)).toMatchObject({
    projectId: "proj-1", body: { connection_id: "connection-1", expected_editor_revision: 4, max_turns: 20, max_repairs: 5, goal: "Review the subtitle timing" },
  });
  const resume = await screen.findByRole("button", { name: "Resume run" }, { timeout: 3500 });
  fireEvent.click(screen.getByText("Technical details"));
  expect(screen.getByText("Listen to the preview.")).toBeVisible();
  expect(screen.getByText("apply_segment_changes")).toBeVisible();
  expect(refresh).toHaveBeenCalled();
  expect(api.calls.find((c) => c.method === "GET" && c.path === runPath)?.projectId).toBe("proj-1");
  await user.click(resume);
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)).toMatchObject({ projectId: "proj-1", method: "POST" });
  await user.click(await screen.findByRole("button", { name: "Cancel run" }));
  const dialog = await screen.findByRole("dialog", { name: "Cancel AI run" });
  await user.click(within(dialog).getByRole("button", { name: "Cancel run" }));
  expect(await screen.findByText("Cancelled", { selector: "strong" })).toBeVisible();
  expect(api.calls.find((c) => c.path === `${runPath}/cancel`)).toMatchObject({ projectId: "proj-1", method: "POST" });
});

it("accepts five repairs and validates the same repair range as the API", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [] })
    .on("POST", sourceRuns, aiRun({ max_repairs: 5 }));
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  const repairs = await screen.findByLabelText("Maximum repairs");
  for (const value of ["0", "5", "10"]) {
    fireEvent.change(repairs, { target: { value } });
    expect(repairs).toBeValid();
  }
  for (const value of ["-1", "11", "2.5", ""]) {
    fireEvent.change(repairs, { target: { value } });
    expect(repairs).toBeInvalid();
  }
  fireEvent.change(repairs, { target: { value: "5" } });
  await user.click(screen.getByRole("button", { name: "Start AI workflow" }));
  expect(api.calls.find((c) => c.method === "POST" && c.path === sourceRuns)?.body).toMatchObject({ max_repairs: 5 });
});
it("recovers an existing run and retains a local subtitle edit when its server revision moves", async () => {
  const older = fixtureEditorState();
  const newer = { ...older, editor_revision: 5 };
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [paused] })
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [] }))
    .on("GET", "/sources/src-1/editor", older)
    .on("GET", "/sources/src-1/preview", fixturePreview(older));
  const { user } = renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);

  const sourceText = await screen.findByLabelText("Source text");
  fireEvent.change(sourceText, { target: { value: "Local subtitle edit" } });
  api.on("GET", "/sources/src-1/editor", newer).on("GET", "/sources/src-1/preview", fixturePreview(newer));
  await user.click(screen.getByRole("tab", { name: "AI Workflow" }));
  expect(await screen.findByRole("button", { name: "Resume run" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Start AI workflow" })).toBeNull();
  expect(await screen.findByText("This source changed in the background. Your edits are kept.")).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "Subtitles" }));
  expect(screen.getByLabelText("Source text")).toHaveValue("Local subtitle edit");
  expect(screen.queryByRole("heading", { name: "AI Workflow" })).toBeNull();
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

it("extends an exhausted run in place when resuming", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ state: "waiting_review", step: "review_required", turn_count: 20 })] })
    .on("GET", `${runPath}/changes`, { changes: [] })
    .on("POST", `${runPath}/resume`, aiRun({ max_turns: 60, turn_count: 20 }));
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  const limit = await screen.findByLabelText("Total turn limit");
  expect(limit).toHaveValue(40);
  fireEvent.change(limit, { target: { value: "20" } });
  expect(screen.getByRole("button", { name: "Resume run" })).toBeDisabled();
  fireEvent.change(limit, { target: { value: "60" } });
  await user.click(screen.getByRole("button", { name: "Resume run" }));
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)).toMatchObject({
    projectId: "proj-1", method: "POST", body: { max_turns: 60 },
  });
  expect(api.calls.filter((c) => c.method === "POST" && c.path === sourceRuns)).toHaveLength(0);
});

it("can save pending subtitle approvals from AI Workflow before resuming with the saved revision", async () => {
  const before = fixtureEditorState();
  const saved = fixtureEditorState({ editor_revision: 15 });
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [paused] })
    .on("GET", `${runPath}/changes`, { changes: [] })
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [] }))
    .on("GET", "/sources/src-1/editor", before)
    .on("GET", "/sources/src-1/preview", fixturePreview(before))
    .on("PUT", "/sources/src-1/editor", () => {
      api.on("GET", "/sources/src-1/editor", saved).on("GET", "/sources/src-1/preview", fixturePreview(saved));
      return { state: saved, id_map: {} };
    })
    .on("POST", `${runPath}/resume`, aiRun({ state: "queued" }));
  const { user } = renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  await user.click(await screen.findByRole("button", { name: /Approve all/ }));
  await user.click(screen.getByRole("tab", { name: "AI Workflow" }));
  expect(await screen.findByRole("button", { name: "Resume run" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Save editor changes" }));
  const resume = await screen.findByRole("button", { name: "Resume run" });
  await vi.waitFor(() => expect(resume).toBeEnabled());
  await user.click(resume);
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)?.body).toMatchObject({ expected_editor_revision: 15 });
});

it("explains what the review checkpoint needs when subtitles were already approved", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ mode: "ai_auto", state: "waiting_review", step: "review_required", issues: [] })] })
    .on("GET", `${runPath}/changes`, { changes: [] });
  renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  expect(await screen.findByRole("note", { name: "Review required" })).toHaveTextContent("AI saved its progress before pausing");
  expect(screen.getByRole("note", { name: "Review required" })).toHaveTextContent("Subtitle approval only confirms the text");
});

it("puts the reason for an audio review checkpoint beside the run status", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ state: "waiting_review", step: "review_required", issues: [{ type: "audio_review_required", detail: "Listen and compare the preview." }] })] })
    .on("GET", `${runPath}/changes`, { changes: [] });
  renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  const guidance = await screen.findByRole("note", { name: "Review required" });
  expect(guidance).toHaveTextContent("AI still needs to finish checking the generated audio");
  expect(screen.getByText("Listen and compare the preview.")).not.toBeVisible();
  fireEvent.click(screen.getByText("Technical details"));
  expect(screen.getByText("Listen and compare the preview.")).toBeVisible();
});

it("shows current subtitle and voice status while keeping the AI diagnostic collapsed", async () => {
  const detail = 'Blocked: editor_revision=20, translation_status="stale", INVALID_STATE_TRANSITION';
  const editor = fixtureEditorState();
  editor.segments = editor.segments.map((s) => ({ ...s, review_status: "approved", translation_status: "stale" }));
  editor.dependencies.voice_track = { state: "current", artifact_id: "track", engine_changed: false };
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ state: "waiting_review", step: "review_required", issues: [{ type: "owner_review", detail }] })] })
    .on("GET", `${runPath}/changes`, { changes: [] });
  const subtitles = vi.fn(), audio = vi.fn();
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={20} editorState={editor} draftBlocked={false} onReviewDraft={subtitles} onListenAudio={audio} onSourceChange={vi.fn()} />, api);
  const guidance = await screen.findByRole("note", { name: "Review required" });
  expect(guidance).toHaveTextContent("Your subtitles are approved");
  expect(guidance).toHaveTextContent("3 translations need confirmation");
  expect(guidance).toHaveTextContent("Voice audio is ready");
  expect(screen.getByText(detail)).not.toBeVisible();
  await user.click(screen.getByRole("button", { name: "Open Subtitles" }));
  expect(subtitles).toHaveBeenCalledOnce();
  await user.click(screen.getByRole("button", { name: "Listen to voice" }));
  expect(audio).toHaveBeenCalledOnce();
  await user.click(screen.getByText("Technical details"));
  expect(screen.getByText(detail)).toBeVisible();
});

it("requires an explicit choice to retry a missing model response with a longer timeout", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ state: "waiting_review", step: "request_unknown", turn_count: 21, max_turns: 40 })] })
    .on("GET", `${runPath}/changes`, { changes: [] })
    .on("POST", `${runPath}/resume`, aiRun({ max_turns: 40, turn_count: 21 }));
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  const resume = await screen.findByRole("button", { name: "Resume run" });
  expect(resume).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Request timeout (seconds)"), { target: { value: "300" } });
  await user.click(screen.getByRole("checkbox", { name: /Retry unanswered model request/ }));
  await user.click(resume);
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)).toMatchObject({
    body: { max_turns: 40, retry_model_request: true, request_timeout_s: 300 },
  });
});

it("raises an exhausted repair limit when resuming", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ state: "waiting_review", step: "review_required", turn_count: 28, max_turns: 40, repair_count: 3 })] })
    .on("GET", `${runPath}/changes`, { changes: [] })
    .on("POST", `${runPath}/resume`, aiRun({ max_turns: 40, turn_count: 28, repair_count: 3, max_repairs: 5 }));
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  const repairs = await screen.findByLabelText("Total repair limit");
  expect(repairs).toHaveValue(5);
  fireEvent.change(repairs, { target: { value: "2" } });
  expect(screen.getByRole("button", { name: "Resume run" })).toBeDisabled();
  fireEvent.change(repairs, { target: { value: "5" } });
  await user.click(screen.getByRole("button", { name: "Resume run" }));
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)).toMatchObject({
    body: { max_turns: 40, max_repairs: 5 },
  });
});
