import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { AIRunPanel } from "@/features/ai/AIRunPanel";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fixtureEditorState } from "../editor/fixtures";
import { aiRun, connection } from "./fixtures";

beforeEach(() => localStorage.clear());

const sourceRuns = "/sources/src-1/ai-runs";
const runPath = "/ai-runs/run-1";
const paused = aiRun({
  state: "waiting_review", step: "quality_gate", turn_count: 4, repair_count: 1,
  issues: [{ code: "audio_review_unavailable", message: "Listen to the preview." }],
  changes: [{ tool: "apply_segment_changes", applied_revision: 5 }],
});

it("can run AI again after cancelling, using the saved video and note", async () => {
  const stopped = aiRun({ state: "cancelled", step: "cancelled" });
  const api = createMockApi()
    .on("GET", sourceRuns, { runs: [stopped] })
    .on("GET", `${runPath}/changes`, { changes: [] })
    .on("POST", `${sourceRuns}/continue`, aiRun({ id: "run-2", state: "queued" }))
    .on("GET", "/ai-runs/run-2/changes", { changes: [] });
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={7}
    draftBlocked={false} onSourceChange={vi.fn()} />, api);
  await user.click(await screen.findByRole("button", { name: "Run AI again" }));
  expect(api.calls.find((c) => c.path === `${sourceRuns}/continue`)).toMatchObject({
    method: "POST", projectId: "proj-1", body: { note: null },
  });
  expect(await screen.findByRole("button", { name: "Cancel run" })).toBeVisible();
  expect(api.calls.some((c) => c.path === `${runPath}/resume`)).toBe(false);
});

it("keeps Run AI again visible but disabled until edits are saved", async () => {
  const api = createMockApi().on("GET", sourceRuns, { runs: [aiRun({ state: "cancelled" })] })
    .on("GET", `${runPath}/changes`, { changes: [] });
  renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={7}
    draftBlocked onSourceChange={vi.fn()} />, api);
  expect(await screen.findByRole("button", { name: "Run AI again" })).toBeDisabled();
  expect(screen.getByText(/Save your changes and resolve/)).toBeVisible();
});

it("polls review data, resumes, then cancels", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection({ key_present: true })] })
    .on("GET", sourceRuns, { runs: [aiRun()] })
    .on("GET", runPath, paused)
    .on("POST", `${runPath}/resume`, aiRun({ state: "running", step: "resume" }))
    .on("POST", `${runPath}/cancel`, aiRun({ state: "cancelled" }));
  const refresh = vi.fn();
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={refresh} />, api);
  const resume = await screen.findByRole("button", { name: "Resume run" }, { timeout: 3500 });
  fireEvent.click(screen.getByText("Technical details"));
  expect(screen.getByText("Listen to the preview.")).toBeVisible();
  expect(screen.getByText("apply_segment_changes")).toBeVisible();
  expect(refresh).toHaveBeenCalled();
  expect(api.calls.find((c) => c.method === "GET" && c.path === runPath)?.projectId).toBe("proj-1");
  await user.click(resume);
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)).toMatchObject({ projectId: "proj-1", method: "POST" });
  await user.click(await screen.findByRole("button", { name: "Cancel run" }));
  const dialog = await screen.findByRole("alertdialog", { name: "Cancel AI run" });
  await user.click(within(dialog).getByRole("button", { name: "Cancel run" }));
  expect(await screen.findByText("Cancelled", { selector: "strong" })).toBeVisible();
  expect(api.calls.find((c) => c.path === `${runPath}/cancel`)).toMatchObject({ projectId: "proj-1", method: "POST" });
});

it("shows nothing until there is a run", async () => {
  const api = createMockApi().on("GET", sourceRuns, { runs: [] });
  renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked onSourceChange={vi.fn()} />, api);
  await vi.waitFor(() => expect(api.calls.some((c) => c.path === sourceRuns)).toBe(true));
  expect(screen.queryByRole("region")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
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


it("explains what the review checkpoint needs when subtitles were already approved", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection()] })
    .on("GET", sourceRuns, { runs: [aiRun({ state: "waiting_review", step: "review_required", issues: [] })] })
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

it.each([
  ["PROVIDER_UNREACHABLE", /^Could not reach the API\. Retrying at .+ \(2\/5\)$/],
  ["MODEL_OUTCOME_UNKNOWN", /^The connection was lost while the AI was replying, so it may charge again\. Retrying at .+ \(2\/5\)$/],
  ["RUN_INTERRUPTED", /^The AI run was interrupted\. Continuing at .+ \(2\/5\)$/],
  ["MODEL_INVALID_RESPONSE", /^The model's answer could not be used\. Retrying at .+ \(2\/5\)$/],
])("shows the retry reason and clock time for %s", async (retry_code, label) => {
  const waiting = aiRun({
    state: "queued", step: "request", error_detail: "Could not connect to the API endpoint. Retrying in 15 s (2/5)",
    retry_next_at: "2026-12-30T07:05:00Z", retry_attempt: 2, retry_limit: 5, retry_code,
  });
  const api = createMockApi()
    .on("GET", sourceRuns, { runs: [waiting] })
    .on("GET", `${runPath}/changes`, { changes: [] });
  renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={7}
    draftBlocked={false} onSourceChange={vi.fn()} />, api);
  expect(await screen.findByText(label)).toBeVisible();
  if (retry_code !== "PROVIDER_UNREACHABLE") expect(screen.queryByText(/^Could not reach the API/)).toBeNull();
});

it("says how many automatic retries were made before the run stopped", async () => {
  const stopped = aiRun({ state: "failed", step: "failed", auto_retries_used: 3, error_detail: "Could not connect to the API endpoint" });
  const api = createMockApi().on("GET", sourceRuns, { runs: [stopped] }).on("GET", `${runPath}/changes`, { changes: [] });
  renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={7}
    draftBlocked={false} onSourceChange={vi.fn()} />, api);
  expect(await screen.findByText("Stopped after 3 automatic retries.")).toBeVisible();
});

it("sends the owner's answer with Resume and clears it", async () => {
  const api = createMockApi()
    .on("GET", AI_CONNECTIONS, { connections: [connection({ key_present: true })] })
    .on("GET", sourceRuns, { runs: [aiRun()] })
    .on("GET", runPath, paused)
    .on("POST", `${runPath}/resume`, aiRun({ state: "running", step: "resume" }));
  const { user } = renderWithApi(<AIRunPanel api={api} projectId="proj-1" sourceId="src-1" editorRevision={4} draftBlocked={false} onSourceChange={vi.fn()} />, api);
  const box = await screen.findByLabelText("Answer the AI", undefined, { timeout: 3500 });
  await user.type(box, "Yes, fix every timing.");
  await user.click(screen.getByRole("button", { name: "Resume run" }));
  expect(api.calls.find((c) => c.path === `${runPath}/resume`)?.body).toMatchObject({ note: "Yes, fix every timing." });
});

it("shares the typed answer so another Resume button can send it", async () => {
  const { setAnswerDraft, answerDraft } = await import("@/features/ai/answer-draft");
  setAnswerDraft("run-x", "Yes");
  expect(answerDraft("run-x")).toBe("Yes");
  setAnswerDraft("run-x", "");
  expect(answerDraft("run-x")).toBe("");
});
