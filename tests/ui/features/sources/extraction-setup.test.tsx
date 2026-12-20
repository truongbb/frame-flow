import { beforeEach, describe, expect, it } from "vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { ExtractionConfig, ExtractionConfigPut, SourceDetail } from "@/lib/api/types";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const ROUTE = "/projects/p1/sources/s1/extraction";
const REGION = { x: 0.1, y: 0.8, width: 0.8, height: 0.15 };
const config = (o?: Partial<ExtractionConfig>): ExtractionConfig => ({ source_video_id: "s1", revision: 2, mode: "ocr", region: REGION, sample_fps: 2, ocr_merge_gap_ms: 750,
  asr_model_id: null, ocr_model_id: "rapidocr-v1", source_hash: "h", updated_at: "", ...o });
const MODELS = [fx.model(), fx.model({ model_id: "ocr-bad", default: false, status: "corrupt" }), fx.model({ model_id: "whisper-small", area: "asr", backend: "faster-whisper", default: true, status: "not_installed" })];
function setup(detail: SourceDetail, models = MODELS): MockApi {
  return createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", "/sources/s1", detail).on("GET", "/models", { models });
}
const lastPut = (api: MockApi) => api.calls.filter((c) => c.method === "PUT").at(-1)?.body as ExtractionConfigPut;
const startButton = () => screen.getByRole("button", { name: "Start extraction" });

describe("extraction setup", () => {
  it("restores progress and completion review when reopening a running extraction", async () => {
    const job = fx.job({ id: "jx", kind: "extract", state: "running", step: "Reading on-screen text" });
    const api = setup(fx.sourceDetail({ source: { active_extraction_id: "e1" }, extraction_config: config(), jobs: [job] }))
      .on("GET", "/jobs/jx", fx.jobView({ ...job, revision: 2 }));
    const { events } = renderApp({ route: ROUTE, api });
    await screen.findByRole("progressbar", { name: "Extraction progress" });
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    act(() => events.sockets[0].emit({ job_id: "jx", job_revision: 2, state: "running", step: "Reading on-screen text", progress: 0.4 }));
    await waitFor(() => expect(screen.getByRole("progressbar", { name: "Extraction progress" })).toHaveAttribute("value", "0.4"));
    api.on("GET", "/sources/s1", fx.sourceDetail({ source: { active_extraction_id: "e1" }, extraction_config: config(), pending_extraction: { id: "e2", job_id: "jx", source_video_id: "s1", config_revision: 2, mode: "ocr", status: "complete", created_at: "" } }));
    act(() => useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "jx", kind: "extract", state: "waiting_review", revision: 3, error_code: "EXTRACTION_REPLACEMENT_PENDING" })));
    expect(await screen.findByRole("button", { name: "Use new subtitles" })).toBeVisible();
  });
  it("reveals replacement approval when a newly started extraction finishes", async () => {
    const api = setup(fx.sourceDetail({ source: { active_extraction_id: "e1" }, extraction_config: config() }))
      .on("POST", "/sources/s1/extract", { job_id: "jx", extraction_id: "e2" })
      .on("GET", "/jobs/jx", fx.jobView({ id: "jx", kind: "extract", state: "running", revision: 2 }));
    const { user } = renderApp({ route: ROUTE, api });
    await screen.findByLabelText("OCR model");
    await user.click(startButton());
    await waitFor(() => expect(api.calls.some((call) => call.path === "/jobs/jx")).toBe(true));
    api.on("GET", "/sources/s1", fx.sourceDetail({ source: { active_extraction_id: "e1" }, extraction_config: config(), pending_extraction: { id: "e2", job_id: "jx", source_video_id: "s1", config_revision: 2, mode: "ocr", status: "complete", created_at: "" } }));
    act(() => useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "jx", kind: "extract", state: "waiting_review", revision: 3, error_code: "EXTRACTION_REPLACEMENT_PENDING" })));
    expect(await screen.findByRole("button", { name: "Use new subtitles" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Current subtitles" })).toBeNull();
  });
  it("explains automatic activation instead of asking for an approval that does not exist", async () => {
    renderApp({ route: ROUTE, api: setup(fx.sourceDetail({ source: { active_extraction_id: "e2" }, extraction_config: config() })) });
    const panel = await screen.findByRole("region", { name: "Current subtitles" });
    expect(panel).toHaveTextContent("No replacement approval is pending");
    expect(within(panel).getByRole("link", { name: "Review subtitles in Editor" })).toHaveAttribute("href", "/projects/p1/sources/s1/editor");
    expect(screen.queryByRole("button", { name: "Use new subtitles" })).toBeNull();
  });
  it("requires a region for OCR and an installed model of the right area", async () => {
    const { user } = renderApp({ route: ROUTE, api: setup(fx.sourceDetail({ extraction_config: config({ region: null, ocr_model_id: null }) })) });
    const ocr = await screen.findByLabelText("OCR model");
    expect(within(ocr).getByRole("option", { name: /ocr-bad .* — install in Settings/ })).toBeDisabled();
    expect(within(ocr).getByRole("option", { name: "rapidocr-v1 (rapidocr 1.0, 1.5 MB)" })).toBeEnabled();
    expect(ocr).toHaveValue("rapidocr-v1"); // default preselected
    expect(screen.getByText("Draw the subtitle region")).toBeVisible();
    await user.selectOptions(ocr, "");
    expect(screen.getByText("Choose an OCR model")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Mode"), "hybrid");
    expect(await screen.findByText("Install the model in Settings first")).toBeVisible();
    expect(startButton()).toBeDisabled();
  });
  it("saves the config with the expected revision and starts only the saved revision", async () => {
    const api = setup(fx.sourceDetail({ extraction_config: config() }))
      .on("PUT", "/sources/s1/extraction-config", (b: unknown) => config({ ...(b as ExtractionConfigPut), revision: 3 }))
      .on("POST", "/sources/s1/extract", { job_id: "jx", extraction_id: "e2" })
      .on("GET", "/jobs/jx", fx.jobView({ id: "jx", kind: "extract", state: "running", step: "ocr", revision: 2 }));
    const { user, events } = renderApp({ route: ROUTE, api });
    const fps = await screen.findByLabelText("Sample FPS");
    expect(startButton()).toBeEnabled();
    await user.clear(fps); await user.type(fps, "3");
    expect(startButton()).toBeDisabled();
    expect(screen.getByText("Save settings before starting")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(startButton()).toBeEnabled());
    expect(lastPut(api)).toEqual({ expected_revision: 2, mode: "ocr", region: REGION, sample_fps: 3, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: "rapidocr-v1" });
    await user.click(startButton());
    await waitFor(() => expect(api.calls.find((c) => c.path === "/sources/s1/extract")?.body).toEqual({ config_revision: 3, source_hash: "h" }));
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    events.sockets[0].emit({ job_id: "jx", job_revision: 5, state: "running", step: "ocr", progress: 0.25 });
    await waitFor(() => expect(screen.getByRole("progressbar", { name: "Extraction progress" })).toHaveAttribute("value", "0.25"));
  });
  it("sends expected_revision null when the source has no config yet", async () => {
    const api = setup(fx.sourceDetail({ extraction_config: null })).on("PUT", "/sources/s1/extraction-config", config({ revision: 1 }));
    const { user } = renderApp({ route: ROUTE, api });
    await screen.findByLabelText("Mode");
    await user.selectOptions(screen.getByLabelText("Mode"), "embedded");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api)).toMatchObject({ expected_revision: null, mode: "embedded" });
  });
  it("disables start until the source is downloaded", async () => {
    renderApp({ route: ROUTE, api: setup(fx.sourceDetail({ source: { source_hash: null }, extraction_config: config() })) });
    expect(await screen.findByText("Waiting for download")).toBeVisible();
    expect(startButton()).toBeDisabled();
  });
  it("keeps the draft on a config revision conflict", async () => {
    const api = setup(fx.sourceDetail({ extraction_config: config() })).fail("PUT", "/sources/s1/extraction-config", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 5 } });
    const { user } = renderApp({ route: ROUTE, api });
    const gap = await screen.findByLabelText("OCR merge gap (ms)");
    await user.clear(gap); await user.type(gap, "900");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Settings changed elsewhere (now revision 5).")).toBeVisible();
    expect(screen.getByLabelText("OCR merge gap (ms)")).toHaveValue(900);
    expect(screen.getByRole("button", { name: "Reload" })).toBeVisible();
  });
  it("maps M3 field errors to fields", async () => {
    const api = setup(fx.sourceDetail({ extraction_config: config() })).fail("PUT", "/sources/s1/extraction-config", { status: 422, code: "VALIDATION_FAILED", field_errors: { "body.sample_fps": ["Unsupported sample rate"] } });
    const { user } = renderApp({ route: ROUTE, api });
    const fps = await screen.findByLabelText("Sample FPS");
    await user.clear(fps); await user.type(fps, "1.5");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Unsupported sample rate")).toBeVisible();
  });
  it("activates the pending extraction with the expected active extraction and editor revision", async () => {
    const pending = { id: "e2", source_video_id: "s1", job_id: "jw", config_revision: 2, mode: "ocr" as const, status: "complete" as const, created_at: "" };
    const api = setup(fx.sourceDetail({ source: { active_extraction_id: "e1", editor_revision: 7 }, extraction_config: config(), pending_extraction: pending }))
      .on("POST", "/sources/s1/extractions/e2/activate", { source_video_id: "s1", active_extraction_id: "e2", editor_revision: 8 });
    const { user } = renderApp({ route: ROUTE, api });
    const panel = await screen.findByRole("region", { name: "Replacement review" });
    expect(panel).toHaveTextContent("Approve new subtitles");
    const before = api.calls.filter((c) => c.path === "/sources/s1").length;
    await user.click(within(panel).getByRole("button", { name: "Use new subtitles" }));
    await waitFor(() => expect(api.calls.find((c) => c.path.endsWith("/activate"))?.body).toEqual({ expected_active_extraction_id: "e1", expected_editor_revision: 7, replace_edited: true }));
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/sources/s1").length).toBe(before + 1));
  });
  it("keeps current subtitles by cancelling the waiting extract job", async () => {
    const pending = { id: "e2", source_video_id: "s1", job_id: "jw", config_revision: 2, mode: "ocr" as const, status: "complete" as const, created_at: "" };
    const api = setup(fx.sourceDetail({ extraction_config: config(), pending_extraction: pending })).on("POST", "/jobs/jw/cancel", fx.jobView({ id: "jw", state: "cancelled", revision: 4 }));
    const { user } = renderApp({ route: ROUTE, api });
    await user.click(await screen.findByRole("button", { name: "Keep current subtitles" }));
    await waitFor(() => expect(api.calls.find((c) => c.path === "/jobs/jw/cancel")).toMatchObject({ method: "POST", projectId: "p1" }));
  });
  it("sends the region normalized from the orientation-correct frame", async () => {
    const api = setup(fx.sourceDetail({ source: { width: 1080, height: 1920 }, extraction_config: config({ region: null }) }))
      .on("PUT", "/sources/s1/extraction-config", config({ revision: 3 }));
    const { user } = renderApp({ route: ROUTE, api });
    const surface = await screen.findByRole("application", { name: "OCR search area" });
    expect(surface.style.aspectRatio).toBe("1080 / 1920");
    stubRect(surface, { left: 0, top: 0, width: 270, height: 480 });
    fireEvent.pointerDown(surface, { clientX: 27, clientY: 384, pointerId: 1, button: 0 });
    fireEvent.pointerMove(surface, { clientX: 400, clientY: 600, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 400, clientY: 600, pointerId: 1 });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).region).toEqual({ x: 0.1, y: 0.8, width: 0.9, height: 0.2 });
  });
});
