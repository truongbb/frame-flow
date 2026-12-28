import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { BridgeProvider, type NativeBridge } from "@/app/providers";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { createEditorStore } from "@/features/editor/store";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import { patchSegment } from "@/features/editor/model";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { createStudioStore } from "@/features/studio/studio-store";
import { StudioProvider } from "@/features/studio/StudioContext";
import { SubtitlesPanel } from "@/features/studio/panels/SubtitlesPanel";
import { Timeline } from "@/features/studio/Timeline";
import { TopBar } from "@/features/studio/TopBar";
import type { NormRect } from "@/lib/geometry";
import type {
  EditorState, ExtractionConfig, ExtractionConfigPut, RenderSpecValue, SetupPut, SourceDetail,
} from "@/lib/api/types";
import type { MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx, merge, type DeepPartial } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { fixtureEditorState, fixtureSegment } from "../editor/fixtures";
import { renderStudio, studioApi } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

const REGION = { x: 0.1, y: 0.8, width: 0.8, height: 0.15 };
const config = (o?: Partial<ExtractionConfig>): ExtractionConfig => ({ source_video_id: "s1", revision: 2, mode: "ocr", region: REGION, sample_fps: 2, ocr_merge_gap_ms: 750,
  asr_model_id: null, ocr_model_id: "rapidocr-v1", source_hash: "h", updated_at: "", ...o });
const MODELS = [fx.model(), fx.model({ model_id: "ocr-bad", default: false, status: "corrupt" }), fx.model({ model_id: "whisper-small", area: "asr", backend: "faster-whisper", default: true, status: "not_installed" })];
const PENDING = { id: "e2", source_video_id: "s1", job_id: "jx", config_revision: 2, mode: "ocr" as const, status: "complete" as const, created_at: "" };

const specWithBox = (box: NormRect | null): RenderSpecValue => ({ ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: box });
/** The editor state studioApi serves, so a handler can serve the next revision of it. */
const editorState = (o: Partial<EditorState> = {}) =>
  fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null, ...o });
/** The source detail studioApi serves, for a handler that changes it. */
const detailWith = (o: DeepPartial<SourceDetail>) =>
  fx.sourceDetail(merge<DeepPartial<SourceDetail>>({ source: { id: "s1" }, setup_status: "ready_to_start", extraction_config: null }, o));

/** The studio's engine with the subtitle box (the OCR area) drawn at `box` and the extraction models installed. */
function panelApi(detail: DeepPartial<SourceDetail>, o: { box?: NormRect | null; editor?: Partial<EditorState>; preview?: "none" | "playable" } = {}): MockApi {
  return studioApi({ detail, preview: o.preview, editor: { render_spec: specWithBox(o.box === undefined ? REGION : o.box), ...o.editor } })
    .on("GET", "/models", { models: MODELS });
}
const lastPut = (api: MockApi) => api.calls.filter((c) => c.method === "PUT" && c.path === "/sources/s1/extraction-config").at(-1)?.body as ExtractionConfigPut;
const startButton = () => screen.getByRole("button", { name: "Start extraction" });
const saveButton = () => screen.getByRole("button", { name: "Save" });

/** The panel (and optionally the docked timeline and the top bar) over loaded stores, so a test can move the playhead. */
async function renderPanel(api: MockApi, o: { timeline?: boolean; topBar?: boolean; native?: NativeBridge } = {}) {
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1"), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  const player = { current: null as VideoCanvasHandle | null };
  const value = { api, projectId: "p1", sourceId: "s1", studio, editor, player, panel: "subtitles" as const, setPanel: () => undefined };
  const view = render(<BridgeProvider native={o.native ?? createFakeNative()}><MemoryRouter><StudioProvider value={value}>
    {o.topBar && <TopBar />}<SubtitlesPanel />{o.timeline && <Timeline />}
  </StudioProvider></MemoryRouter></BridgeProvider>);
  return { ...view, studio, editor, user: userEvent.setup() };
}
function drag(el: Element, from: [number, number], to: [number, number]) {
  fireEvent.pointerDown(el, { clientX: from[0], clientY: from[1], pointerId: 1, button: 0 });
  fireEvent.pointerMove(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
  fireEvent.pointerUp(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
}

describe("subtitles panel: extraction (ported from extraction-setup)", () => {
  it("restores progress and completion review when reopening a running extraction", async () => {
    const job = fx.job({ id: "jx", kind: "extract", state: "running", step: "Reading on-screen text" });
    const api = panelApi({ source: { active_extraction_id: "e1" }, extraction_config: config(), jobs: [job] })
      .on("GET", "/jobs/jx", fx.jobView({ ...job, revision: 2 }));
    const { events } = renderStudio({ api, panel: "subtitles" });
    await screen.findByRole("progressbar", { name: "Extraction progress" });
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    act(() => events.sockets[0].emit({ job_id: "jx", job_revision: 2, state: "running", step: "Reading on-screen text", progress: 0.4 }));
    await waitFor(() => expect(screen.getByRole("progressbar", { name: "Extraction progress" })).toHaveAttribute("value", "0.4"));
    api.on("GET", "/sources/s1", detailWith({ source: { active_extraction_id: "e1" }, extraction_config: config(), pending_extraction: PENDING }));
    act(() => useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "jx", kind: "extract", state: "waiting_review", revision: 3, error_code: "EXTRACTION_REPLACEMENT_PENDING" })));
    expect(await screen.findByRole("button", { name: "Use new subtitles" })).toBeVisible();
  });
  it("says why an extraction failed", async () => {
    const job = fx.job({ id: "jx", kind: "extract", state: "running" });
    const api = panelApi({ extraction_config: config(), jobs: [job] }).on("GET", "/jobs/jx", fx.jobView({ ...job, revision: 2 }));
    renderStudio({ api, panel: "subtitles" });
    await screen.findByRole("progressbar", { name: "Extraction progress" });
    act(() => useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "jx", kind: "extract", state: "failed", revision: 3,
      error_code: "BACKEND_UNAVAILABLE", error_detail: "No module named 'rapidocr'" })));
    const status = screen.getByRole("group", { name: "Extraction job" });
    expect(await within(status).findByRole("alert")).toHaveTextContent("The processing backend is not available.No module named 'rapidocr'");
  });
  it("reveals replacement approval when a newly started extraction finishes", async () => {
    const api = panelApi({ source: { active_extraction_id: "e1" }, extraction_config: config() })
      .on("POST", "/sources/s1/extract", { job_id: "jx", extraction_id: "e2" })
      .on("GET", "/jobs/jx", fx.jobView({ id: "jx", kind: "extract", state: "running", revision: 2 }));
    const { user } = renderStudio({ api, panel: "subtitles" });
    await screen.findByLabelText("OCR model");
    await user.click(startButton());
    await waitFor(() => expect(api.calls.some((call) => call.path === "/jobs/jx")).toBe(true));
    api.on("GET", "/sources/s1", detailWith({ source: { active_extraction_id: "e1" }, extraction_config: config(), pending_extraction: PENDING }));
    act(() => useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "jx", kind: "extract", state: "waiting_review", revision: 3, error_code: "EXTRACTION_REPLACEMENT_PENDING" })));
    expect(await screen.findByRole("button", { name: "Use new subtitles" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Current subtitles" })).toBeNull();
  });
  it("explains automatic activation instead of asking for an approval that does not exist", async () => {
    renderStudio({ api: panelApi({ source: { active_extraction_id: "e2" }, extraction_config: config() }), panel: "subtitles" });
    const panel = await screen.findByRole("region", { name: "Current subtitles" });
    expect(panel).toHaveTextContent("Current subtitles are active");
    expect(panel).toHaveTextContent("No replacement approval is pending");
    expect(within(panel).queryByRole("link")).toBeNull();     // the old Editor link: the studio is the editor
    expect(screen.queryByRole("button", { name: "Use new subtitles" })).toBeNull();
  });
  it("requires a region for OCR and an installed model of the right area", async () => {
    const { user } = renderStudio({ api: panelApi({ extraction_config: config({ region: null, ocr_model_id: null }) }, { box: null }), panel: "subtitles" });
    const ocr = await screen.findByLabelText("OCR model");
    expect(within(ocr).getByRole("option", { name: /ocr-bad .* — install in Settings/ })).toBeDisabled();
    expect(within(ocr).getByRole("option", { name: "rapidocr-v1 (rapidocr 1.0, 1.5 MB)" })).toBeEnabled();
    expect(ocr).toHaveValue("rapidocr-v1"); // default preselected
    expect(screen.getByText("Draw the subtitle region")).toBeVisible();
    expect(screen.getByRole("button", { name: "Draw OCR search area" })).toBeVisible();
    await user.selectOptions(ocr, "");
    expect(screen.getByText("Choose an OCR model")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Mode"), "hybrid");
    expect(await screen.findByText("Install the model in Settings first")).toBeVisible();
    expect(startButton()).toBeDisabled();
  });
  it("saves the config with the expected revision and starts only the saved revision", async () => {
    const api = panelApi({ extraction_config: config() });
    api.on("PUT", "/sources/s1/extraction-config", (b: unknown) => {
      const saved = config({ ...(b as ExtractionConfigPut), revision: 3 });
      api.on("GET", "/sources/s1", detailWith({ extraction_config: saved }));
      return saved;
    })
      .on("POST", "/sources/s1/extract", { job_id: "jx", extraction_id: "e2" })
      .on("GET", "/jobs/jx", fx.jobView({ id: "jx", kind: "extract", state: "running", step: "ocr", revision: 2 }));
    const { user, events } = renderStudio({ api, panel: "subtitles" });
    const fps = await screen.findByLabelText("Sample FPS");
    await waitFor(() => expect(startButton()).toBeEnabled());
    await user.clear(fps); await user.type(fps, "3");
    expect(startButton()).toBeDisabled();
    expect(screen.getByText("Save before starting")).toBeVisible();
    await user.click(saveButton());
    await waitFor(() => expect(startButton()).toBeEnabled());
    expect(lastPut(api)).toEqual({ expected_revision: 2, mode: "ocr", region: REGION, sample_fps: 3, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: "rapidocr-v1" });
    await user.click(startButton());
    await waitFor(() => expect(api.calls.find((c) => c.path === "/sources/s1/extract")?.body).toEqual({ config_revision: 3, source_hash: "h" }));
    await waitFor(() => expect(events.sockets.length).toBeGreaterThan(0));
    act(() => events.sockets[0].emit({ job_id: "jx", job_revision: 5, state: "running", step: "ocr", progress: 0.25 }));
    await waitFor(() => expect(screen.getByRole("progressbar", { name: "Extraction progress" })).toHaveAttribute("value", "0.25"));
  });
  it("sends expected_revision null when the source has no config yet", async () => {
    const api = panelApi({ extraction_config: null }).on("PUT", "/sources/s1/extraction-config", config({ revision: 1 }));
    const { user } = renderStudio({ api, panel: "subtitles" });
    await screen.findByLabelText("Mode");
    await user.selectOptions(screen.getByLabelText("Mode"), "embedded");
    await user.click(saveButton());
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api)).toMatchObject({ expected_revision: null, mode: "embedded" });
  });
  it("disables start until the source is downloaded", async () => {
    renderStudio({ api: panelApi({ source: { source_hash: null }, extraction_config: config() }), panel: "subtitles" });
    expect(await screen.findByText("Waiting for download")).toBeVisible();
    expect(startButton()).toBeDisabled();
  });
  it("keeps the draft on a config revision conflict", async () => {
    const api = panelApi({ extraction_config: config() }).fail("PUT", "/sources/s1/extraction-config", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 5 } });
    const { user } = renderStudio({ api, panel: "subtitles" });
    const gap = await screen.findByLabelText("OCR merge gap (ms)");
    await user.clear(gap); await user.type(gap, "900");
    await user.click(saveButton());
    expect(await screen.findByText("Settings changed elsewhere (now revision 5).")).toBeVisible();
    expect(screen.getByLabelText("OCR merge gap (ms)")).toHaveValue(900);
    expect(screen.getByRole("button", { name: "Reload" })).toBeVisible();
  });
  it("maps M3 field errors to fields", async () => {
    const api = panelApi({ extraction_config: config() }).fail("PUT", "/sources/s1/extraction-config", { status: 422, code: "VALIDATION_FAILED", field_errors: { "body.sample_fps": ["Unsupported sample rate"] } });
    const { user } = renderStudio({ api, panel: "subtitles" });
    const fps = await screen.findByLabelText("Sample FPS");
    await user.clear(fps); await user.type(fps, "1.5");
    await user.click(saveButton());
    expect(await screen.findByText("Unsupported sample rate")).toBeVisible();
  });
  it("activates the pending extraction with the expected active extraction and editor revision", async () => {
    const pending = { ...PENDING, job_id: "jw" };
    const api = panelApi({ source: { active_extraction_id: "e1", editor_revision: 7 }, extraction_config: config(), pending_extraction: pending });
    api.on("POST", "/sources/s1/extractions/e2/activate", () => {
      // The activation writes editor revision 8, which the studio waits to show.
      api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 8, active_extraction_id: "e2", render_spec: specWithBox(REGION) }));
      return { source_video_id: "s1", active_extraction_id: "e2", editor_revision: 8 };
    });
    const { user } = renderStudio({ api, panel: "subtitles" });
    const panel = await screen.findByRole("region", { name: "Replacement review" });
    expect(panel).toHaveTextContent("Approve new subtitles");
    const before = api.calls.filter((c) => c.path === "/sources/s1").length;
    await user.click(within(panel).getByRole("button", { name: "Use new subtitles" }));
    await waitFor(() => expect(api.calls.find((c) => c.path.endsWith("/activate"))?.body).toEqual({ expected_active_extraction_id: "e1", expected_editor_revision: 7, replace_edited: true }));
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/sources/s1").length).toBe(before + 1));
  });
  it("keeps current subtitles by cancelling the waiting extract job", async () => {
    const pending = { ...PENDING, job_id: "jw" };
    const api = panelApi({ extraction_config: config(), pending_extraction: pending }).on("POST", "/jobs/jw/cancel", fx.jobView({ id: "jw", state: "cancelled", revision: 4 }));
    const { user } = renderStudio({ api, panel: "subtitles" });
    await user.click(await screen.findByRole("button", { name: "Keep current subtitles" }));
    await waitFor(() => expect(api.calls.find((c) => c.path === "/jobs/jw/cancel")).toMatchObject({ method: "POST", projectId: "p1" }));
  });
  it("sends the region normalized from the orientation-correct frame", async () => {
    // The OCR area is the subtitle box: draw the box, change a setting, and the config carries the box as its region.
    const api = panelApi({ source: { width: 1080, height: 1920 }, extraction_config: config({ region: null }) }, { box: null });
    api.on("PUT", "/sources/s1/setup", (b: unknown) => {
      const body = b as SetupPut;
      api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 5, render_spec: body.render_spec }));
      return { editor_revision: 5, extraction_config_revision: 2, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
    }).on("PUT", "/sources/s1/extraction-config", config({ revision: 3 }));
    const { user } = renderStudio({ api, panel: "subtitles" });
    const surface = await screen.findByTestId("region-surface");
    expect(surface.style.aspectRatio).toBe("1080 / 1920");
    stubRect(surface, { left: 0, top: 0, width: 270, height: 480 });
    drag(surface, [27, 384], [400, 600]);
    const fps = screen.getByLabelText("Sample FPS");
    await user.clear(fps); await user.type(fps, "3");
    await user.click(saveButton());
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).region).toEqual({ x: 0.1, y: 0.8, width: 0.9, height: 0.2 });
  });
});

describe("subtitles panel", () => {
  it("drawing the OCR search area draws the subtitle box", async () => {
    const api = panelApi({ extraction_config: config() }, { box: null });
    api.on("PUT", "/sources/s1/setup", (b: unknown) => {
      const body = b as SetupPut;
      api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 5, render_spec: body.render_spec }));
      return { editor_revision: 5, extraction_config_revision: 2, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
    });
    const { user } = renderStudio({ api, panel: "subtitles" });
    await user.click(await screen.findByRole("button", { name: "Draw OCR search area" }));
    expect(screen.getByRole("button", { name: "Done, back to the video" })).toBeInTheDocument();
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    drag(surface, [100, 400], [900, 475]);
    expect(await screen.findByText("OCR search area: the subtitle box")).toBeVisible();
    await user.click(saveButton());
    await waitFor(() => expect(api.calls.some((c) => c.method === "PUT")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save" })).toBeNull()); // nothing left to save
    const puts = api.calls.filter((c) => c.method === "PUT");
    expect(puts.map((c) => c.path)).toEqual(["/sources/s1/setup"]);
    const body = puts[0].body as SetupPut;
    expect(body.render_spec.subtitle_box).toEqual({ x: 0.1, y: 0.8, width: 0.8, height: 0.15 });
    expect(body).not.toHaveProperty("extraction_region");
  });
  it("shows the subtitle box as the OCR area, and no area for modes that do not read the screen", async () => {
    const { user } = renderStudio({ api: panelApi({ extraction_config: config() }), panel: "subtitles" });
    expect(await screen.findByText("OCR search area: the subtitle box")).toBeVisible();
    expect(screen.getByText(/OCR reads inside the subtitle box first/)).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Mode"), "asr");
    expect(screen.queryByText("OCR search area: the subtitle box")).toBeNull();
    expect(screen.queryByRole("button", { name: "Draw OCR search area" })).toBeNull();
    expect(screen.queryByLabelText("OCR model")).toBeNull();
    expect(screen.getByLabelText("ASR model")).toBeVisible();
  });
  it("disables the extraction actions while saving, busy or locked", async () => {
    const api = panelApi({ source: { active_extraction_id: "e1" }, extraction_config: config(), pending_extraction: { ...PENDING, job_id: "jw" } });
    const { studio } = await renderPanel(api);
    const use = screen.getByRole("button", { name: "Use new subtitles" });
    const keep = screen.getByRole("button", { name: "Keep current subtitles" });
    const draw = screen.getByRole("button", { name: "Draw OCR search area" });
    // A pending extraction does not block a new start; only the states below do.
    await waitFor(() => expect(startButton()).toBeEnabled());
    const states = [{ saving: true }, { busy: true }, { detail: { ...studio.getState().detail!, workflow_status: "ai_running" as const } }];
    for (const patch of states) {
      const before = studio.getState();
      act(() => studio.setState(patch));
      for (const b of [startButton(), use, keep, draw]) expect(b).toBeDisabled();
      act(() => studio.setState({ saving: before.saving, busy: before.busy, detail: before.detail }));
      expect(use).toBeEnabled();
    }
    studio.getState().dispose();
  });
  it("uses new subtitles only from a saved editor draft, then shows them in place of the old ones", async () => {
    const api = panelApi({ source: { active_extraction_id: "e1", editor_revision: 4 }, extraction_config: config(), pending_extraction: { ...PENDING, job_id: "jw" } });
    api.on("POST", "/sources/s1/extractions/e2/activate", () => {
      api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 5, active_extraction_id: "e2", render_spec: specWithBox(REGION),
        segments: [fixtureSegment("n1", 0, 0, 1500, "新", "mới")] }));
      return { source_video_id: "s1", active_extraction_id: "e2", editor_revision: 5 };
    });
    const { studio, editor, user } = await renderPanel(api);
    act(() => editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "sửa" })));
    const use = screen.getByRole("button", { name: "Use new subtitles" });
    expect(use).toBeDisabled();
    expect(screen.getByText("Save your changes before using the new subtitles.")).toBeVisible();
    act(() => editor.getState().discardDraft());
    expect(use).toBeEnabled();
    await user.click(use);
    await waitFor(() => expect(editor.getState().history?.present.segments.map((s) => s.id)).toEqual(["n1"]));
    expect(editor.getState().serverAhead).toBe(false);
    studio.getState().dispose();
  });
  it("keeps Start off once a job is queued, before its first snapshot and while it is only created", async () => {
    const api = panelApi({ extraction_config: config() }).on("POST", "/sources/s1/extract", { job_id: "jx", extraction_id: "e2" });
    const job = api.defer("GET", "/jobs/jx");
    const { user } = renderStudio({ api, panel: "subtitles" });
    await waitFor(() => expect(startButton()).toBeEnabled());
    await user.click(startButton());
    await waitFor(() => expect(api.calls.some((c) => c.path === "/jobs/jx")).toBe(true));
    expect(screen.getByText("An extraction is already running")).toBeVisible();
    expect(startButton()).toBeDisabled();
    act(() => job.resolve(fx.jobView({ id: "jx", kind: "extract", state: "created", revision: 1 })));
    await waitFor(() => expect(useSyncStore.getState().jobs.jx?.state).toBe("created"));
    expect(startButton()).toBeDisabled();
  });
  it("treats a created extraction job of the video as running", async () => {
    const created = fx.job({ id: "jc", kind: "extract", state: "created" });
    const api = panelApi({ extraction_config: config(), jobs: [created] }).on("GET", "/jobs/jc", fx.jobView({ ...created, revision: 1 }));
    renderStudio({ api, panel: "subtitles" });
    expect(await screen.findByText("An extraction is already running")).toBeVisible();
    expect(startButton()).toBeDisabled();
  });
  it("keeps the studio busy while Use new subtitles runs: no subtitle edits or Save until the new lines show", async () => {
    const api = panelApi({ source: { active_extraction_id: "e1", editor_revision: 4 }, extraction_config: config(), pending_extraction: { ...PENDING, job_id: "jw" } });
    const activation = api.defer("POST", "/sources/s1/extractions/e2/activate");
    const { user } = renderStudio({ api, panel: "subtitles" });
    // An extraction setting changed: Save has something to save, and "Use new subtitles" stays available.
    const fps = await screen.findByLabelText("Sample FPS");
    await user.clear(fps); await user.type(fps, "3");
    await waitFor(() => expect(saveButton()).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Use new subtitles" }));
    await waitFor(() => expect(saveButton()).toBeDisabled());
    expect(screen.getByLabelText("Translated text")).toBeDisabled();               // the panel's subtitle editor
    expect(screen.getByRole("button", { name: "Approve all" })).toBeDisabled();    // the docked timeline
    api.on("GET", "/sources/s1/editor", editorState({ editor_revision: 5, active_extraction_id: "e2", render_spec: specWithBox(REGION),
      segments: [fixtureSegment("n1", 0, 0, 1500, "新", "mới")] }));
    api.on("GET", "/sources/s1", detailWith({ source: { active_extraction_id: "e2", editor_revision: 5 }, extraction_config: config() }));
    act(() => activation.resolve({ source_video_id: "s1", active_extraction_id: "e2", editor_revision: 5 }));
    await waitFor(() => expect(screen.getByLabelText("Translated text")).toHaveValue("mới"));
    expect(screen.getByLabelText("Translated text")).toBeEnabled();
    expect(screen.getByRole("button", { name: "Approve all" })).toBeEnabled();
    expect(saveButton()).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Use new subtitles" })).toBeNull();
  });
  it("blocks saving the old lines when the new subtitles cannot be loaded", async () => {
    // The activation writes editor revision 5, but the editor keeps serving revision 4.
    const api = panelApi({ source: { active_extraction_id: "e1" }, extraction_config: config(), pending_extraction: { ...PENDING, job_id: "jw" } })
      .on("POST", "/sources/s1/extractions/e2/activate", { source_video_id: "s1", active_extraction_id: "e2", editor_revision: 5 });
    const { studio, editor, user } = await renderPanel(api);
    await user.click(screen.getByRole("button", { name: "Use new subtitles" }));
    expect(await screen.findByText("Subtitles replaced, but the new lines could not be loaded. Reopen this video to see them.")).toBeVisible();
    expect(editor.getState().conflict).toEqual({ currentRevision: 5 });
    expect(studio.getState().busy).toBe(false);
    studio.getState().dispose();
  });
  it("keeps the studio busy while Start extraction runs: no subtitle edits until the job is queued", async () => {
    const api = panelApi({ extraction_config: config() }).on("GET", "/jobs/jx", fx.jobView({ id: "jx", kind: "extract", state: "queued", revision: 1 }));
    const request = api.defer("POST", "/sources/s1/extract");
    const { user } = renderStudio({ api, panel: "subtitles" });
    await waitFor(() => expect(startButton()).toBeEnabled());
    await user.click(startButton());
    await waitFor(() => expect(screen.getByLabelText("Translated text")).toBeDisabled());
    expect(screen.getByRole("button", { name: "Approve all" })).toBeDisabled();
    expect(startButton()).toBeDisabled();
    act(() => request.resolve({ job_id: "jx", extraction_id: "e2" }));
    await waitFor(() => expect(screen.getByLabelText("Translated text")).toBeEnabled());
    expect(screen.getByRole("button", { name: "Approve all" })).toBeEnabled();
    expect(await screen.findByText("Extraction · Queued")).toBeVisible();
    expect(startButton()).toBeDisabled();                                            // the queued job is running
  });
  it("disables Save while Start extraction runs, even with an unsaved AI note", async () => {
    const api = panelApi({ extraction_config: config() }).on("GET", "/jobs/jx", fx.jobView({ id: "jx", kind: "extract", state: "queued", revision: 1 }));
    const request = api.defer("POST", "/sources/s1/extract");
    const { studio, user } = await renderPanel(api, { topBar: true });
    act(() => studio.getState().setNote("Keep names"));          // unsaved, but not a draft that blocks Start
    expect(saveButton()).toBeEnabled();
    await user.click(startButton());
    expect(studio.getState().busy).toBe(true);
    expect(saveButton()).toBeDisabled();
    act(() => request.resolve({ job_id: "jx", extraction_id: "e2" }));
    await waitFor(() => expect(studio.getState().busy).toBe(false));
    expect(saveButton()).toBeEnabled();
    studio.getState().dispose();
  });
  it("shows an extraction or activation failure once, in the panel only", async () => {
    const api = panelApi({ source: { active_extraction_id: "e1", editor_revision: 4 }, extraction_config: config(), pending_extraction: { ...PENDING, job_id: "jw" } })
      .fail("POST", "/sources/s1/extract", { status: 500, code: "INTERNAL", message: "Extractor crashed." })
      .fail("POST", "/sources/s1/extractions/e2/activate", { status: 500, code: "INTERNAL", message: "Activation crashed." });
    const { studio, user } = await renderPanel(api);
    await user.click(startButton());
    await waitFor(() => expect(api.calls.some((c) => c.path === "/sources/s1/extract")).toBe(true));
    await waitFor(() => expect(studio.getState().busy).toBe(false));
    expect(await screen.findAllByRole("alert")).toHaveLength(1);
    expect(studio.getState().error).toBeNull();          // the panel owns this error
    await user.click(screen.getByRole("button", { name: "Use new subtitles" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/sources/s1/extractions/e2/activate")).toBe(true));
    await waitFor(() => expect(studio.getState().busy).toBe(false));
    expect(studio.getState().error).toBeNull();
    expect(studio.getState().status).toBe("ready");
    studio.getState().dispose();
  });
  it("shows Vietnamese copy", async () => {
    renderStudio({ api: panelApi({ extraction_config: config() }), panel: "subtitles", locale: "vi" });
    expect(await screen.findByText("Vùng quét OCR: khung phụ đề")).toBeVisible();
    expect(screen.getByText(/OCR đọc trong khung phụ đề trước/)).toBeVisible();
  });
});

describe("subtitles panel: segments", () => {
  it("edits source and translation text, timing, set-to-playhead, split, merge, delete and approve", async () => {
    const { studio, editor } = await renderPanel(panelApi({ extraction_config: config() }));
    act(() => editor.getState().select({ segmentId: "b" }));
    fireEvent.change(screen.getByLabelText("Translated text"), { target: { value: "hai!" } });
    fireEvent.change(screen.getByLabelText("Source text"), { target: { value: "乙!" } });
    const start = screen.getByLabelText("Start time");
    fireEvent.change(start, { target: { value: "00:01.100" } });
    fireEvent.blur(start);
    act(() => studio.getState().setUi({ currentMs: 1900 }));
    fireEvent.click(screen.getByRole("button", { name: "Set end to playhead" }));
    act(() => studio.getState().setUi({ currentMs: 1200 }));
    fireEvent.click(screen.getByRole("button", { name: "Set start to playhead" }));
    // A text edit marks the line edited; approving it afterwards sticks.
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    const b = () => editor.getState().history!.present.segments.find((s) => s.id === "b")!;
    expect(b()).toMatchObject({ start_ms: 1200, end_ms: 1900, translated_text: "hai!", source_text: "乙!", review_status: "approved" });
    act(() => studio.getState().setUi({ currentMs: 1500 }));
    fireEvent.click(screen.getByRole("button", { name: "Split at playhead" }));
    fireEvent.click(screen.getByRole("button", { name: "Merge with next" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const ops = editor.getState().history!.present.commands.map((c) => c.op);
    for (const op of ["patch", "split", "merge", "delete"]) expect(ops).toContain(op);
    studio.getState().dispose();
  });
  it("queues retranslate and regenerate voice for one line", async () => {
    const segments = [fixtureSegment("a", 0, 0, 1000, "甲", "một"), { ...fixtureSegment("b", 1, 1000, 2000, "乙", "hai"), translation_status: "stale" as const }];
    const api = panelApi({ extraction_config: config() }, { editor: { segments } })
      .on("POST", "/sources/s1/translate", { job_id: "jt", segment_ids: ["b"] })
      .on("POST", "/sources/s1/voice", { job_id: "jv", segment_ids: ["b"] });
    const { studio, editor } = await renderPanel(api);
    act(() => editor.getState().select({ segmentId: "b" }));
    fireEvent.click(screen.getByRole("button", { name: "Re-translate this line" }));
    await waitFor(() => expect(api.calls.find((c) => c.path === "/sources/s1/translate")).toMatchObject({ method: "POST", body: { segment_ids: ["b"] } }));
    fireEvent.click(screen.getByRole("button", { name: "Regenerate voice for this line" }));
    await waitFor(() => expect(api.calls.find((c) => c.path === "/sources/s1/voice")).toMatchObject({ method: "POST", body: { segment_ids: ["b"] } }));
    expect(await screen.findByText("Job queued")).toBeVisible();
    studio.getState().dispose();
  });
  it("follow-playhead keeps the playing subtitle in view", async () => {
    const segments = Array.from({ length: 40 }, (_, i) => fixtureSegment(`s${i}`, i, i * 1000, i * 1000 + 900, `src ${i}`, `vi ${i}`));
    const { studio, user } = await renderPanel(panelApi({ extraction_config: config() }, { editor: { segments } }), { timeline: true });
    const grid = screen.getByRole("grid", { name: "Subtitles" });
    act(() => studio.getState().setUi({ currentMs: 30_500 }));
    await waitFor(() => expect(grid.scrollTop).toBeGreaterThan(0));
    const follow = screen.getByRole("switch", { name: "Follow playhead" });
    expect(follow).toBeChecked();
    await user.click(follow);
    expect(studio.getState().ui.follow).toBe(false);
    grid.scrollTop = 0;
    act(() => studio.getState().setUi({ currentMs: 35_500 }));
    expect(grid.scrollTop).toBe(0);
    studio.getState().dispose();
  });
  it("keeps the newly merged subtitle selected instead of jumping to the first line", async () => {
    const { studio, editor } = await renderPanel(panelApi({ extraction_config: config() }));
    act(() => { editor.getState().select({ segmentId: "b" }); studio.getState().setUi({ currentMs: 1500 }); });
    fireEvent.click(screen.getByRole("button", { name: "Merge with next" }));
    const selected = editor.getState().selection.segmentId;
    expect(editor.getState().history?.present.segments.find((s) => s.id === selected)?.translated_text).toBe("hai ba");
    expect(screen.getByRole("textbox", { name: "Translated text" })).toHaveValue("hai ba");
    studio.getState().dispose();
  });
  it("plays the media artifact rather than requesting the voice database row as a file", async () => {
    const state = editorState({ render_spec: specWithBox(REGION) });
    state.segments[0].voice = { state: "ready", voice_artifact_id: "voice-row", artifact_id: "audio-file", duration_ms: 1000 };
    const api = panelApi({ extraction_config: config() }).on("GET", "/sources/s1/editor", state);
    const requestMediaUrl = vi.fn(async () => "asset://voice.wav");
    const { studio } = await renderPanel(api, { native: createFakeNative({ requestMediaUrl }) });
    await waitFor(() => expect(requestMediaUrl).toHaveBeenCalledWith("p1", "audio-file"));
    expect(await screen.findByLabelText("Segment voice")).toBeVisible();
    // Listening must not silently approve/reject subtitle text as an audio review.
    expect(screen.queryByRole("button", { name: "Approve voice" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject voice" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Play voice" })).toBeNull();
    studio.getState().dispose();
  });
});

describe("subtitles panel: voices longer than their lines", () => {
  const failed = (duration_ms: number) => ({ state: "failed" as const, voice_artifact_id: "v", artifact_id: "a", duration_ms });
  const lines = [
    { ...fixtureSegment("a", 0, 1000, 3500, "甲", "một"), voice: failed(2867) },    // 1 s of silence before it
    { ...fixtureSegment("b", 1, 3500, 5000, "乙", "hai"), voice: failed(1700) },     // none, but 1.4× fits
    { ...fixtureSegment("c", 2, 5000, 6000, "丙", "ba"), voice: failed(3000) },      // too long at any speed
    { ...fixtureSegment("d", 3, 6000, 9000, "丁", "bốn") },
  ];

  it("lists every such line, leads to each, and makes room for those it can", async () => {
    const api = panelApi({ source: { active_extraction_id: "e1" }, extraction_config: config() }, { editor: { segments: lines, duration_ms: 9000 } });
    const { editor, user } = await renderPanel(api, { timeline: true });
    const card = within(screen.getByRole("region", { name: "Voice too long for its line" }));
    expect(card.getAllByRole("listitem")).toHaveLength(3);
    const list = within(screen.getByRole("grid"));
    expect(list.getAllByText("Voice too long")).toHaveLength(3);
    await user.click(card.getByRole("button", { name: /hai/ }));
    expect(editor.getState().selection.segmentId).toBe("b");

    await user.click(card.getByRole("button", { name: "Start 1 line earlier" }));
    expect(editor.getState().history?.present.segments[0].start_ms).toBeLessThan(1000);
    expect(card.getAllByRole("listitem")).toHaveLength(2);
    await user.click(card.getByRole("button", { name: /Speak faster, up to 1\.4/ }));
    expect(card.getAllByRole("listitem")).toHaveLength(1);
    expect(card.queryByRole("button", { name: /Speak faster/ })).toBeNull();
    expect(card.getByText(/too long even at 1\.5×/)).toBeVisible();

    act(() => editor.getState().apply((d) => patchSegment(d, "c", { translated_text: "gọn" })));
    expect(card.getByText(/Every line now has enough room/)).toBeVisible();
    expect(list.queryByText("Voice too long")).toBeNull();
  });
});
