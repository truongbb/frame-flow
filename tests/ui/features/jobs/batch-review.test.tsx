import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { apiError, createMockApi, type MockApi } from "../../support/mock-api";
import { createFakeEvents } from "../../support/fake-events";
import { createFakeSidecar } from "../../support/fake-sidecar";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { BatchView } from "@/lib/api/types";
import { translateIn } from "@/i18n";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const ROUTE = "/projects/p1/batches/b1";
const item = (id: string, review: Parameters<typeof fx.review>[0], title = id) => fx.batchItem({ source: { id, title }, review: fx.review(review) });
function mixed(): BatchView {
  return fx.batchView({ batch: { revision: 1, status: "needs_review", input_count: 5, completed_count: 3, failed_count: 1, applied_preset: fx.preset({ name: "Douyin 9:16" }) }, sources: [
    item("s1", { state: "needs_attention", reasons: ["TTS_OVERFLOW", "PROVIDER_OUTCOME_UNKNOWN"], job_id: "j1", job_kind: "tts", job_state: "waiting_review", job_revision: 4 }),
    item("s2", { state: "ready", reasons: [], job_id: "j2", job_kind: "preview_render", job_state: "completed", job_revision: 6 }),
    item("s3", { state: "failed", reasons: ["SOURCE_AUTH_REQUIRED"], job_id: "j3", job_kind: "download", job_state: "failed", job_revision: 3 }),
    item("s4", { state: "processing", reasons: [], job_id: "j4", job_kind: "extract", job_state: "running", job_revision: 2 }),
    item("s5", { state: "pending", reasons: [], job_id: null, job_kind: null, job_state: null, job_revision: null }),
  ], phase: "needs_review", rendered_count: 1 });
}
const baseApi = (view: BatchView = mixed()): MockApi => createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", "/batches/b1", view)
  .on("GET", "/projects/p1/sources?offset=0&limit=24&batch_id=b1", { items: view.sources.map((item) => fx.sourceSummary({ source: item.source, review: item.review, setup_status: item.setup_status })), total: view.sources.length, next_cursor: null });
const readyToStart = (): BatchView => fx.batchView({ batch: { revision: 1, status: "needs_review" }, sources: [
  fx.batchItem({ source: { id: "s1", title: "s1" }, review: fx.review({ state: "pending", job_id: null, job_kind: null, job_state: null, job_revision: null }), setup_status: "ready_to_start" }),
  fx.batchItem({ source: { id: "s2", title: "s2" }, review: fx.review({ state: "pending", job_id: null, job_kind: null, job_state: null, job_revision: null }), setup_status: "ready_to_start" }),
] });
const started = (...ids: string[]) => ({ batch_id: "b1", results: ids.map((id) => ({ source_id: id, started: true, job_ids: [`j-${id}`], error_code: null, ai_run_id: null })) });
describe("batch review", () => {
  it("keeps the batch visible and disables actions while the engine restarts", async () => {
    const sidecar = createFakeSidecar({ state: "ready", port: 5000 });
    renderApp({ route: ROUTE, api: baseApi(), sidecar });
    await screen.findByRole("article", { name: "s2" });
    act(() => sidecar.setState({ state: "starting" }));
    expect(screen.getByRole("heading", { name: "Batch 1" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Render all ready (1)" })).toBeDisabled();
    expect(screen.queryByRole("dialog")).toBeNull();
    act(() => sidecar.setState({ state: "ready", port: 5001 }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Render all ready (1)" })).toBeEnabled());
  });
  it("shows batch summary and source cards with clear error reasons", async () => {
    renderApp({ route: ROUTE, api: baseApi() });
    const sources = await screen.findByRole("region", { name: "Videos" });
    expect(await within(sources).findAllByRole("article")).toHaveLength(5);
    // A card's issue list is its problem button's name (and its tooltip, which Radix renders only while open).
    expect(within(sources).getByRole("button", { name: /Voice is too long.*regenerate subtitles if needed/ })).toBeVisible();
    expect(within(sources).getByRole("button", { name: /The video host denied access/ })).toBeVisible();
    expect(screen.getByRole("region", { name: "Batch progress" })).toBeVisible();
    expect(screen.getByText("Preset: Douyin 9:16")).toBeVisible();
    expect(screen.getByRole("region", { name: "Batch progress" })).toHaveTextContent("1 completed · 1 failed · 5 total");
    expect(within(screen.getByRole("region", { name: "Batch summary" })).getAllByRole("group")).toHaveLength(4);
  });
  it("updates readiness when the last job completes after the initial GET", async () => {
    const first = fx.batchView({ batch: { revision: 1, status: "running" }, sources: [item("s1", { state: "processing", job_id: "j1", job_kind: "preview_render", job_state: "running", job_revision: 2 })] });
    const api = baseApi(first);
    const events = createFakeEvents({ autoAuthenticate: true });
    renderApp({ route: ROUTE, api, events });
    await screen.findByRole("region", { name: "Batch progress" });
    expect(screen.getByRole("button", { name: "Render all ready (0)" })).toBeDisabled();
    api.on("GET", "/jobs/j1", fx.jobView({ revision: 3, state: "completed", kind: "preview_render" }));
    api.on("GET", "/batches/b1", fx.batchView({ batch: { revision: 2, status: "completed" }, sources: [item("s1", { state: "ready", job_id: "j1", job_kind: "preview_render", job_state: "completed", job_revision: 3 })] }));
    act(() => events.sockets[0].emit({ job_id: "j1", job_revision: 3, state: "completed", batch_id: "b1", batch_revision: 2 }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Render all ready (1)" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Render all ready (1)" })).toBeEnabled();
    expect(api.calls.some((c) => c.path === "/jobs/j1" && c.projectId === "p1")).toBe(true);
  });
  it("opens the acknowledgement dialog for an outcome-unknown row", async () => {
    const api = baseApi();
    const { user } = renderApp({ route: ROUTE, api });
    const attention = await screen.findByRole("article", { name: "s1" });
    await user.click(within(attention).getByRole("button", { name: /^Retry / }));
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
    expect(screen.getByText("s2: Rendering")).toBeVisible();
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/batches/b1").length).toBe(before + 1));
  });
  it("does not count a video whose voice is out of date, and says why on its card", async () => {
    const view = mixed();
    view.sources[1] = item("s2", { state: "ready", exportable: false, reasons: [], job_id: "j2", job_kind: "preview_render", job_state: "completed", job_revision: 6 });
    // Ready, but no voice was ever made: nothing is out of date yet.
    view.sources[4] = item("s5", { state: "ready", exportable: false, reasons: [], job_id: "j5", job_kind: "extract", job_state: "completed", job_revision: 2 });
    const phases = { s2: "awaiting_approval", s5: "extracted" } as const;
    const api = baseApi(view).on("GET", "/projects/p1/sources?offset=0&limit=24&batch_id=b1", { items: view.sources.map((s) => fx.sourceSummary({
      source: s.source, review: s.review, setup_status: s.setup_status, ...(s.source.id in phases ? { phase: phases[s.source.id as keyof typeof phases] } : {}) })), next_cursor: null, total: view.sources.length });
    renderApp({ route: ROUTE, api });
    expect(await screen.findByRole("button", { name: "Render all ready (0)" })).toBeDisabled();
    const outdated = /The voice does not match the current subtitles/;
    expect(within(await screen.findByRole("article", { name: "s2" })).getByRole("button", { name: outdated })).toBeVisible();
    expect(within(screen.getByRole("article", { name: "s5" })).queryByRole("button", { name: outdated })).toBeNull();
  });
  it("disables render all ready when nothing is ready", async () => {
    const view = mixed();
    view.sources = view.sources.filter((s) => s.review.state !== "ready");
    renderApp({ route: ROUTE, api: baseApi(view) });
    expect(await screen.findByRole("button", { name: "Render all ready (0)" })).toBeDisabled();
  });
  it("opens source details from the video title", async () => {
    const { user, location } = renderApp({ route: ROUTE, api: baseApi() });
    await user.click(within(await screen.findByRole("article", { name: "s2" })).getByRole("link", { name: "s2" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/sources/s2?panel=regions"));
  });
  it("shows import results and the start error with a retry start button", async () => {
    const api = baseApi().fail("POST", "/batches/b1/start", { status: 409, code: "INVALID_STATE_TRANSITION" })
      .on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem({ index: 0 }), fx.intakeItem({ index: 1, outcome: "duplicate", source_id: null, existing_source_id: null })] })
      .on("GET", "/presets", []);
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), "https://www.bilibili.com/video/BV1x\nhttps://www.bilibili.com/video/BV2y");
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    const results = await screen.findByRole("region", { name: "Import results" });
    expect(results).toHaveTextContent("Row 2: Duplicate in this batch");
    const alert = screen.getAllByRole("alert").find((a) => a.textContent?.includes("That action is not available in the current state."))!;
    const fetchesBefore = api.calls.filter((c) => c.path === "/batches/b1").length;
    await user.click(within(alert).getByRole("button", { name: "Retry start" }));
    expect(api.calls.filter((c) => c.path === "/batches/b1/start")).toHaveLength(2);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry start" })).toBeNull());
    expect(api.calls.filter((c) => c.path === "/batches/b1").length).toBeGreaterThan(fetchesBefore);
  });
  it("shows an import rejection's translated reason with the engine's specific cause as detail", async () => {
    const api = baseApi().on("POST", "/batches/b1/start", { batch_id: "b1", batch_revision: 2, status: "running", started: [], skipped: [] })
      .on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem({ index: 0 }),
        fx.intakeItem({ index: 1, outcome: "rejected", source_id: null, error_code: "SOURCE_REFERENCE_INVALID", message: "douyin sources are disabled" })] })
      .on("GET", "/presets", []);
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), "https://www.bilibili.com/video/BV1x\nhttps://www.douyin.com/video/7300000000000000000");
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    const results = await screen.findByRole("region", { name: "Import results" });
    expect(within(results).getByText("Row 2: That link or file is not a valid video source.")).toBeVisible();
    expect(within(results).getByText("douyin sources are disabled")).toBeVisible();
  });
  it.each([
    { name: "one result", response: started("s1"), notice: "Started 1 video." },
    { name: "two results", response: started("s1", "s2"), notice: "Started 2 videos." },
    {
      name: "one started, one failed",
      response: { batch_id: "b1", results: [...started("s1").results, { source_id: "s2", started: false, job_ids: [], error_code: "SETUP_INCOMPLETE", ai_run_id: null }] },
      notice: "Started 1 video; 1 could not start (open Set up).",
    },
  ])("reports started counts with plural forms ($name)", async ({ response, notice }) => {
    const api = baseApi(readyToStart()).on("POST", "/batches/b1/start-ready", response);
    const { user } = renderApp({ route: ROUTE, api });
    await user.click(await screen.findByRole("button", { name: "Start all ready (2)" }));
    const dialog = await screen.findByRole("dialog", { name: "Choose how to run" });
    await user.click(within(dialog).getByRole("button", { name: "Start processing" }));
    await waitFor(() => expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", path: "/batches/b1/start-ready", body: { until: "translated" } })));
    // findByText matches the element's whole text, so this is exact: no "1 videos", and the failure clause only in the third case.
    expect(await screen.findByText(notice)).toHaveAttribute("role", "status");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
  it("keeps the start dialog pending while starting and closes it on failure so the error is visible", async () => {
    const api = baseApi(readyToStart());
    const pending = api.defer("POST", "/batches/b1/start-ready");
    const { user } = renderApp({ route: ROUTE, api });
    await user.click(await screen.findByRole("button", { name: "Start all ready (2)" }));
    const dialog = await screen.findByRole("dialog", { name: "Choose how to run" });
    await user.click(within(dialog).getByRole("button", { name: "Start processing" }));
    expect(screen.getByRole("dialog", { name: "Choose how to run" })).toBeVisible();
    pending.reject(apiError({ status: 409, code: "INVALID_STATE_TRANSITION", message: "Batch changed while starting" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByRole("alert")).toHaveTextContent("Batch changed while starting");
  });
  it("shows batch review in Vietnamese", async () => {
    renderApp({ route: ROUTE, api: baseApi(), locale: "vi" });
    expect(await screen.findByRole("region", { name: translateIn("vi", "batch.review.summary") })).toBeVisible();
    expect(screen.getByRole("button", { name: translateIn("vi", "batch.review.renderAll", { count: 1 }) })).toBeVisible();
  });
});
