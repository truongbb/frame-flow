import { screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { EditorPage } from "@/features/editor/EditorPage";
import { createMockApi } from "../../support/mock-api";
import { renderWithApi } from "../../support/render-with-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePreview } from "../editor/fixtures";
import { aiRun } from "./fixtures";

// The approval tests moved to tests/ui/features/studio/ai-panel.test.tsx (P2 Task 11); Task 13 ports these two lock tests.
vi.mock("@/features/editor/preview/VideoCanvas", () => ({ VideoCanvas: () => <div /> }));
beforeEach(() => localStorage.clear());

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
