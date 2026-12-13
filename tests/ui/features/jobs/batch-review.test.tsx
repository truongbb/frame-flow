import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { createFakeEvents } from "../../support/fake-events";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { BatchView } from "@/lib/api/types";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const ROUTE = "/projects/p1/batches/b1";
const item = (id: string, review: Parameters<typeof fx.review>[0], title = id) => fx.batchItem({ source: { id, title }, review: fx.review(review) });
function mixed(): BatchView {
  return fx.batchView({ batch: { revision: 1, status: "needs_review", input_count: 5, completed_count: 1, failed_count: 1, applied_preset: fx.preset({ name: "Douyin 9:16" }) }, sources: [
    item("s1", { state: "needs_attention", reasons: ["TTS_OVERFLOW", "PROVIDER_OUTCOME_UNKNOWN"], job_id: "j1", job_kind: "tts", job_state: "waiting_review", job_revision: 4 }),
    item("s2", { state: "ready", reasons: [], job_id: "j2", job_kind: "preview_render", job_state: "completed", job_revision: 6 }),
    item("s3", { state: "failed", reasons: ["SOURCE_AUTH_REQUIRED"], job_id: "j3", job_kind: "download", job_state: "failed", job_revision: 3 }),
    item("s4", { state: "processing", reasons: [], job_id: "j4", job_kind: "extract", job_state: "running", job_revision: 2 }),
    item("s5", { state: "pending", reasons: [], job_id: null, job_kind: null, job_state: null, job_revision: null }),
  ] });
}
const baseApi = (view: BatchView = mixed()): MockApi => createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", "/batches/b1", view);
const group = (name: string) => screen.getByRole("region", { name: new RegExp(`^${name}`) });

describe("batch review", () => {
  it("groups sources by review state with reason labels", async () => {
    renderApp({ route: ROUTE, api: baseApi() });
    const attention = await screen.findByRole("region", { name: /^Needs attention/ });
    expect(within(attention).getByText("Voice too long for its slot")).toBeVisible();
    expect(within(attention).getByText(/Provider request outcome unknown/)).toBeVisible();
    const failed = group("Failed");
    expect(within(failed).getByText("Login or fresh cookies required")).toBeVisible();
    expect(within(failed).getByText("SOURCE_AUTH_REQUIRED")).toBeVisible();
    const progress = group("In progress");
    expect(within(progress).getByText("s4")).toBeVisible();
    expect(within(progress).getByText("s5")).toBeVisible();
    expect(within(group("Ready")).getByText("s2")).toBeVisible();
    expect(screen.getByText(/2 of 5 done/)).toHaveTextContent("Preset: Douyin 9:16");
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent?.replace(/\d+$/, "").trim());
    expect(headings).toEqual(["Needs attention", "Ready", "Failed", "In progress"]);
  });
  it("updates readiness when the last job completes after the initial GET", async () => {
    const first = fx.batchView({ batch: { revision: 1, status: "running" }, sources: [item("s1", { state: "processing", job_id: "j1", job_kind: "preview_render", job_state: "running", job_revision: 2 })] });
    const api = baseApi(first);
    const events = createFakeEvents({ autoAuthenticate: true });
    renderApp({ route: ROUTE, api, events });
    await screen.findByRole("region", { name: /^In progress/ });
    expect(screen.getByRole("button", { name: "Render all ready (0)" })).toBeDisabled();
    api.on("GET", "/jobs/j1", fx.jobView({ revision: 3, state: "completed", kind: "preview_render" }));
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 2, status: "completed" }, sources: [item("s1", { state: "ready", job_id: "j1", job_kind: "preview_render", job_state: "completed", job_revision: 3 })] }));
    act(() => events.sockets[0].emit({ job_id: "j1", job_revision: 3, state: "completed", batch_id: "b1", batch_revision: 2 }));
    expect(await screen.findByRole("region", { name: /^Ready/ })).toHaveTextContent("s1");
    expect(screen.getByRole("button", { name: "Render all ready (1)" })).toBeEnabled();
    expect(api.calls.some((c) => c.path === "/jobs/j1" && c.projectId === "p1")).toBe(true);
  });
  it("opens the acknowledgement dialog for an outcome-unknown row", async () => {
    const api = baseApi();
    const { user } = renderApp({ route: ROUTE, api });
    const attention = await screen.findByRole("region", { name: /^Needs attention/ });
    await user.click(within(attention).getByRole("button", { name: "Retry" }));
    expect(screen.getByRole("dialog", { name: "Retry may charge again" })).toBeVisible();
    expect(api.calls.some((c) => c.path.includes("/retry"))).toBe(false);
  });
  it("renders all ready sources and reports stale dependencies per source", async () => {
    const view = mixed();
    view.sources[4] = item("s5", { state: "ready", job_id: "j5", job_kind: "preview_render", job_state: "completed", job_revision: 2 });
    const api = baseApi(view).on("POST", "/batches/b1/render-ready", { batch_id: "b1", results: [
      { source_id: "s2", job_id: "r1", snapshot_id: "x", error_code: null, affected_ids: [] },
      { source_id: "s5", job_id: null, snapshot_id: null, error_code: "DEPENDENCIES_STALE", affected_ids: ["v1"] },
    ] });
    const { user } = renderApp({ route: ROUTE, api });
    const button = await screen.findByRole("button", { name: "Render all ready (2)" });
    const before = api.calls.filter((c) => c.path === "/batches/b1").length;
    await user.click(button);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.calls.find((c) => c.path === "/batches/b1/render-ready")).toMatchObject({ method: "POST", body: { source_ids: null }, projectId: "p1" });
    expect(await screen.findByText(/Not rendered: dependencies changed/)).toHaveTextContent("1 item");
    expect(screen.getByText("Rendering")).toBeVisible();
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/batches/b1").length).toBe(before + 1));
  });
  it("disables render all ready when nothing is ready", async () => {
    const view = mixed();
    view.sources = view.sources.filter((s) => s.review.state !== "ready");
    renderApp({ route: ROUTE, api: baseApi(view) });
    expect(await screen.findByRole("button", { name: "Render all ready (0)" })).toBeDisabled();
  });
  it("opens a source in the editor", async () => {
    const { user, location } = renderApp({ route: ROUTE, api: baseApi() });
    await user.click(within(await screen.findByRole("region", { name: /^Ready/ })).getByRole("link", { name: "Open in editor" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/sources/s2/editor"));
  });
  it("shows import results and the start error with a retry start button", async () => {
    const api = baseApi().fail("POST", "/batches/b1/start", { status: 409, code: "INVALID_STATE_TRANSITION" })
      .on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem({ index: 0 }), fx.intakeItem({ index: 1, outcome: "duplicate", source_id: null, existing_source_id: null })] })
      .on("GET", "/presets", []);
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), "https://www.bilibili.com/video/BV1x\nhttps://www.bilibili.com/video/BV2y");
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Create batch and start" }));
    const results = await screen.findByRole("region", { name: "Import results" });
    expect(results).toHaveTextContent("Row 2: Duplicate in this batch");
    const alert = screen.getAllByRole("alert").find((a) => a.textContent?.includes("INVALID_STATE_TRANSITION"))!;
    const fetchesBefore = api.calls.filter((c) => c.path === "/batches/b1").length;
    await user.click(within(alert).getByRole("button", { name: "Retry start" }));
    expect(api.calls.filter((c) => c.path === "/batches/b1/start")).toHaveLength(2);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry start" })).toBeNull());
    expect(api.calls.filter((c) => c.path === "/batches/b1").length).toBeGreaterThan(fetchesBefore);
  });
});
