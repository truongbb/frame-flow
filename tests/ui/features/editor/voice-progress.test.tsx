import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EditorPage } from "@/features/editor/EditorPage";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "./fixtures";

vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));
beforeEach(() => { useSyncStore.getState().reset(); localStorage.clear(); });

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
