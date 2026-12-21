import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EditorPage } from "@/features/editor/EditorPage";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "./fixtures";

vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));
beforeEach(() => { useSyncStore.getState().reset(); localStorage.clear(); });

it("groups video controls with preview and exports the full video without a preview gate", async () => {
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [] }))
    .on("GET", "/sources/src-1/editor", fixtureEditorState())
    .on("GET", "/sources/src-1/preview", fixturePreview())
    .on("POST", "/sources/src-1/render", { job_id: "final", snapshot_id: "snap", job_revision: 1 });
  renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  const actions = within(await screen.findByRole("group", { name: "Video actions" }));
  expect(actions.getByRole("button", { name: "Generate voice" })).toBeVisible();
  expect(actions.getByRole("button", { name: "Show original frame" })).toBeVisible();
  expect(actions.getByRole("button", { name: "Render preview" })).toBeVisible();
  fireEvent.click(actions.getByRole("button", { name: "Export full video" }));
  expect(await screen.findByText("Full video export queued.")).toBeVisible();
  expect(api.calls.find((c) => c.method === "POST" && c.path === "/sources/src-1/render")?.body)
    .toEqual({ expected_editor_revision: 4, voice_artifact_ids: null });
});

it.each([
  ["Render preview", "/sources/src-1/preview-render"],
  ["Export full video", "/sources/src-1/render"],
])("%s stays locked after enqueue, rejects duplicate clicks and unlocks after completion", async (label, route) => {
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [] }))
    .on("GET", "/sources/src-1/editor", fixtureEditorState())
    .on("GET", "/sources/src-1/preview", fixturePreview())
    .on("POST", route, { job_id: "render-job", snapshot_id: "snap", job_revision: 1 });
  const { user } = renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  const button = await screen.findByRole("button", { name: label });
  await user.click(button);
  expect(button).toBeDisabled();
  expect(screen.getByRole("button", { name: "Generate voice" })).toBeDisabled();
  await user.click(button);
  expect(api.calls.filter((c) => c.method === "POST" && c.path === route)).toHaveLength(1);
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "render-job", revision: 2, state: "running" })); });
  expect(button).toBeDisabled();
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "render-job", revision: 3, state: "completed" })); });
  await waitFor(() => expect(button).toBeEnabled());
});

it("shows the voice review error and refreshes audio when a job snapshot ends without an event", async () => {
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [] }))
    .on("GET", "/sources/src-1/editor", fixtureEditorState())
    .on("GET", "/sources/src-1/preview", fixturePreview())
    .on("POST", "/sources/src-1/voice", { job_id: "j1", segment_ids: ["a", "b", "c"] });
  renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  fireEvent.click(await screen.findByRole("button", { name: "Generate voice" }));
  await screen.findByRole("button", { name: "Generating voice…" });
  const before = api.calls.filter((c) => c.path === "/sources/src-1/editor").length;
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "j1", source_video_id: "src-1", revision: 5, state: "waiting_review", error_code: "TTS_LOCAL_FAILED" })); });
  expect(await screen.findByRole("button", { name: "Generate voice" })).toBeEnabled();
  expect(screen.getByRole("alert")).toHaveTextContent("Local voice synthesis failed");
  await waitFor(() => expect(api.calls.filter((c) => c.path === "/sources/src-1/editor").length).toBeGreaterThan(before));
});

it("recovers the running voice job on editor remount and prevents a duplicate generation", async () => {
  const job = fx.job({ id: "existing-voice", source_video_id: "src-1", kind: "tts", state: "running", step: "Generating voice · 12 / 67 segments" });
  const api = createMockApi()
    .on("GET", "/sources/src-1", fx.sourceDetail({ jobs: [job], current_job: job }))
    .on("GET", "/sources/src-1/editor", fixtureEditorState())
    .on("GET", "/sources/src-1/preview", fixturePreview());
  renderWithApi(<EditorPage api={api} projectId="proj-1" sourceId="src-1" events={{ subscribe: () => () => undefined }} />, api);
  expect(await screen.findByRole("button", { name: "Generating voice…" })).toBeDisabled();
  expect(screen.getByRole("progressbar", { name: "Generating voice · 12 / 67 segments" })).toBeVisible();
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
});
