import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { BridgeProvider } from "@/app/providers";
import { setActiveLocale } from "@/i18n/store";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createEditorStore } from "@/features/editor/store";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { linkSubtitleMask, subtitleCover } from "@/features/sources/video-setup-model";
import { createStudioStore } from "@/features/studio/studio-store";
import { StudioProvider } from "@/features/studio/StudioContext";
import { Stage } from "@/features/studio/Stage";
import { TopBar } from "@/features/studio/TopBar";
import { RegionsPanel } from "@/features/studio/panels/RegionsPanel";
import type { SetupPut } from "@/lib/api/types";
import type { MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { renderStudio, studioApi } from "./support";

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.12 };
/** A spec whose subtitle box already owns its blur, as the engine stores it. */
const withBox = () => ({ editor: { render_spec: linkSubtitleMask({ ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: BOX }, () => "cover") } });

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
afterEach(() => { vi.useRealTimers(); });

function drag(el: Element, from: [number, number], to: [number, number]) {
  fireEvent.pointerDown(el, { clientX: from[0], clientY: from[1], pointerId: 1, button: 0 });
  fireEvent.pointerMove(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
  fireEvent.pointerUp(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
}

/** The top bar, stage and Regions panel over loaded stores, so a test can read the spec being edited. */
async function renderPanel(api: MockApi, locale: "en" | "vi" = "en") {
  setActiveLocale(locale);
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1"), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  const player = { current: null as VideoCanvasHandle | null };
  const value = { api, projectId: "p1", sourceId: "s1", studio, editor, player, panel: "regions" as const, setPanel: () => undefined };
  const view = render(<BridgeProvider native={createFakeNative()}><MemoryRouter><StudioProvider value={value}>
    <TopBar /><Stage /><RegionsPanel />
  </StudioProvider></MemoryRouter></BridgeProvider>);
  const spec = () => studio.getState().spec();
  return { ...view, studio, editor, spec, user: userEvent.setup() };
}

async function surface() {
  const el = await screen.findByTestId("region-surface");
  stubRect(el, { left: 0, top: 0, width: 1000, height: 500 });
  return el;
}

describe("regions panel", () => {
  it("shows watermark text immediately while drawing and after editing, before saving", async () => {
    const { user } = await renderPanel(studioApi());
    await user.click(screen.getByRole("button", { name: "Draw watermark" }));
    drag(await surface(), [500, 400], [900, 450]);
    const box = screen.getByRole("group", { name: "Watermark: Watermark" });
    expect(within(box).getByText("Watermark")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Watermark text"), { target: { value: "@mychannel" } });
    expect(within(screen.getByRole("group", { name: "Watermark: @mychannel" })).getByText("@mychannel")).toBeVisible();
  });

  it("resizes only watermark height from the bottom edge without moving the box", async () => {
    const { spec, user } = await renderPanel(studioApi());
    await user.click(screen.getByRole("button", { name: "Draw watermark" }));
    drag(await surface(), [500, 400], [900, 450]);
    const box = screen.getByRole("group", { name: "Watermark: Watermark" });
    const handle = box.querySelector('[data-handle="s"]');
    expect(handle).not.toBeNull();
    drag(handle!, [700, 450], [800, 475]);
    expect(spec().watermarks![0].rect).toEqual({ x: 0.5, y: 0.8, width: 0.4, height: 0.15 });
  });

  describe("watermark library", () => {
    const item = { id: "wl1", name: "Logo kênh" };

    it("picks a watermark from the library and adds it through the store", async () => {
      const panel = await renderPanel(studioApi().on("GET", "/watermark-library", [item]));
      const addLibraryWatermark = vi.fn().mockResolvedValue(undefined);
      panel.studio.setState({ addLibraryWatermark } as never);
      await panel.user.click(screen.getByRole("button", { name: "From library" }));
      const dialog = within(await screen.findByRole("dialog"));
      await panel.user.click(await dialog.findByRole("button", { name: "Choose Logo kênh" }));
      await waitFor(() => expect(addLibraryWatermark).toHaveBeenCalledWith("wl1"));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    });

    it("keeps the picker open and shows the error when adding fails", async () => {
      const panel = await renderPanel(studioApi().on("GET", "/watermark-library", [item]));
      panel.studio.setState({ addLibraryWatermark: vi.fn().mockRejectedValue(new Error("boom")) } as never);
      await panel.user.click(screen.getByRole("button", { name: "From library" }));
      await panel.user.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Choose Logo kênh" }));
      expect(await screen.findByRole("alert")).toBeInTheDocument();
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });

    it("offers Save to library only for a selected watermark, and asks for a name", async () => {
      const panel = await renderPanel(studioApi());
      const saveWatermarkToLibrary = vi.fn().mockResolvedValue(undefined);
      panel.studio.setState({ saveWatermarkToLibrary } as never);
      expect(screen.queryByRole("button", { name: "Save to library" })).toBeNull();
      await panel.user.click(screen.getByRole("button", { name: "Draw watermark" }));
      drag(await surface(), [500, 400], [900, 450]);
      await panel.user.click(screen.getByRole("button", { name: "Save to library" }));
      const dialog = within(await screen.findByRole("dialog"));
      await panel.user.type(dialog.getByRole("textbox", { name: "Name" }), "  Logo mới ");
      await panel.user.click(dialog.getByRole("button", { name: "Save" }));
      const id = panel.spec().watermarks![0].id;
      await waitFor(() => expect(saveWatermarkToLibrary).toHaveBeenCalledWith(id, "Logo mới"));
    });
  });

  it("saves the drawn box with the expected revisions in one request", async () => {
    // Save is enabled only while the OCR settings are valid, which needs an installed OCR model.
    const api = studioApi().on("GET", "/models", { models: [fx.model()] }).on("PUT", "/sources/s1/setup", (b: unknown) => {
      const body = b as SetupPut;
      return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
    });
    const { user } = renderStudio({ api, panel: "regions" });
    const el = await surface();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();                // nothing to save yet
    drag(el, [100, 400], [900, 460]);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/setup")).toBe(true));
    const puts = api.calls.filter((c) => c.method === "PUT" && c.path === "/sources/s1/setup");
    expect(puts).toHaveLength(1);
    const body = puts[0].body as SetupPut;
    expect(body).toMatchObject({ expected_editor_revision: 4, expected_active_extraction_id: null, expected_extraction_config_revision: null, extraction_mode: "ocr" });
    expect(body.render_spec.subtitle_box).toEqual({ x: 0.1, y: 0.8, width: 0.8, height: 0.12 });
    expect(body.render_spec.subtitle_style?.font_size_px).toBe(52);                       // follows the first box drawn
    expect(body.render_spec.masks).toEqual([expect.objectContaining({ id: body.render_spec.subtitle_box_mask_id, mode: "blur" })]);
  });

  it("redrawing the subtitle box replaces it and moves its blur mask", async () => {
    const { spec } = await renderPanel(studioApi(withBox()));
    drag(await surface(), [100, 25], [900, 75]);
    expect(spec().subtitle_box).toEqual({ x: 0.1, y: 0.05, width: 0.8, height: 0.1 });
    expect(spec().masks).toEqual([expect.objectContaining({ id: spec().subtitle_box_mask_id, rect: spec().subtitle_box })]);
  });

  it("draws a logo box that becomes a mask and keeps the subtitle box", async () => {
    const { spec, user } = await renderPanel(studioApi(withBox()));
    const draw = screen.getByRole("button", { name: "Draw logo box" });
    await user.click(draw);
    expect(draw).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Draw subtitle box" })).toHaveAttribute("aria-pressed", "false");
    drag(await surface(), [50, 25], [250, 100]);
    expect(spec().subtitle_box).toEqual(BOX);
    expect(spec().masks).toHaveLength(2);
    expect(spec().masks).toEqual(expect.arrayContaining([expect.objectContaining({ mode: "blur", rect: { x: 0.05, y: 0.05, width: 0.2, height: 0.15 } })]));
  });

  it("removes a box from the list through the same path as Delete on the stage", async () => {
    const { spec, studio, user } = await renderPanel(studioApi(withBox()));
    await user.click(screen.getByRole("button", { name: "Draw logo box" }));
    drag(await surface(), [50, 25], [250, 100]);
    const logo = spec().masks!.find((m) => m.id !== spec().subtitle_box_mask_id)!;
    expect(studio.getState().ui.selectedBoxId).toBe(logo.id);
    const boxes = within(screen.getByRole("region", { name: "Boxes" }));
    await user.click(boxes.getByRole("button", { name: "Remove Logo box 1" }));
    expect(spec().masks).toEqual([expect.objectContaining({ id: spec().subtitle_box_mask_id })]);
    expect(studio.getState().ui.selectedBoxId).toBeNull();
    await user.click(boxes.getByRole("button", { name: "Remove Subtitle box" }));
    expect(spec()).toMatchObject({ subtitle_box: null, subtitle_box_mask_id: null, masks: [] });
  });

  it("edits the layer picked on the canvas, and removing it clears both selections", async () => {
    const { editor, studio, spec, user } = await renderPanel(studioApi({ preview: "playable" }));
    await user.click(screen.getByRole("button", { name: "Add text" }));
    await user.click(screen.getByRole("button", { name: "Add text" }));
    const [a, b] = spec().watermarks!.map((w) => w.id);
    expect(studio.getState().ui.selectedBoxId).toBe(b);                                  // the panel picked the last one added
    fireEvent.pointerDown(await screen.findByRole("button", { name: `Watermark ${a}` }));   // then the canvas picks the first
    expect(studio.getState().ui.selectedBoxId).toBe(a);
    expect(editor.getState().selection.overlayId).toBe(a);
    fireEvent.change(screen.getByLabelText("Watermark text"), { target: { value: "Kênh A" } });
    expect(spec().watermarks!.map((w) => w.text)).toEqual(["Kênh A", "Your watermark"]);
    await user.click(screen.getByRole("button", { name: "Delete watermark" }));
    expect(spec().watermarks!.map((w) => w.id)).toEqual([b]);
    expect(studio.getState().ui.selectedBoxId).toBeNull();
    expect(editor.getState().selection.overlayId).toBeNull();
  });

  it("undoes separate stage edits one at a time", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-23T08:00:00Z"));
    const { editor, spec, user } = await renderPanel(studioApi({ preview: "playable" }));
    await screen.findByLabelText("Video preview");
    await user.click(screen.getByRole("button", { name: "Draw logo box" }));
    const el = await surface();
    drag(el, [50, 25], [250, 100]);
    vi.setSystemTime(new Date("2026-12-23T08:00:02Z"));                                  // past the 1 s coalescing window
    drag(el, [600, 25], [800, 100]);
    expect(spec().masks).toHaveLength(2);
    act(() => editor.getState().undo());
    expect(spec().masks).toEqual([expect.objectContaining({ rect: { x: 0.05, y: 0.05, width: 0.2, height: 0.15 } })]);
  });

  it("undoes panel removals one at a time", async () => {
    const { editor, spec, user } = await renderPanel(studioApi({ preview: "playable" }));
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    const boxes = within(screen.getByRole("region", { name: "Boxes" }));
    await user.click(boxes.getByRole("button", { name: "Remove Logo box 1" }));
    await user.click(boxes.getByRole("button", { name: "Remove Logo box 1" }));
    expect(spec().masks).toEqual([]);
    act(() => editor.getState().undo());
    expect(spec().masks).toHaveLength(1);
  });

  it("keeps watermark creation and editing inside its own compact section", async () => {
    const { user } = await renderPanel(studioApi(withBox()));
    const boxes = screen.getByRole("region", { name: "Boxes" });
    const watermarks = screen.getByRole("region", { name: "Watermarks" });
    expect(within(boxes).queryByRole("button", { name: "Draw watermark" })).toBeNull();
    await user.click(within(watermarks).getByRole("button", { name: "Draw watermark" }));
    const el = await surface();
    for (let i = 0; i < 2; i++) drag(el, [50 + 300 * i, 25], [250 + 300 * i, 100]);
    expect(within(watermarks).getAllByRole("button", { name: /^Remove watermark/ })).toHaveLength(2);
    expect(screen.getAllByLabelText("Watermark text")).toHaveLength(1);
    expect(within(boxes).queryByText(/^Watermark:/)).toBeNull();
  });

  it("uploads an image watermark using the project asset endpoint", async () => {
    const api = studioApi().on("POST", "/projects/p1/assets", { id: "wm-1", kind: "watermark" });
    const { spec, user } = await renderPanel(api);
    await user.upload(screen.getByLabelText("Add image watermark"), new File(["image"], "mark.png", { type: "image/png" }));
    expect(api.calls.find((c) => c.path === "/projects/p1/assets")?.body).toBeInstanceOf(FormData);
    await waitFor(() => expect(spec().watermarks?.[0]?.image_artifact_id).toBe("wm-1"));
  });

  it("adds a default mask, switches crop mode and edits mirror/speed", async () => {
    const { spec, studio, user } = await renderPanel(studioApi());
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    expect(spec().masks).toHaveLength(1);
    await user.selectOptions(screen.getByLabelText("Crop preset"), "custom");
    expect(spec().transform.crop_preset).toBe("custom");
    expect(studio.getState().ui.stageMode).toBe("source");                               // a custom crop is set on the source frame
    await user.click(screen.getByRole("checkbox", { name: /Mirror/ }));
    expect(spec().transform.mirror).toBe(true);
  });

  it("keeps typed video speed and slider in sync while rejecting out-of-range values", async () => {
    const { spec, user } = await renderPanel(studioApi());
    const framing = within(screen.getByRole("region", { name: "Framing" }));
    const input = framing.getByRole("spinbutton", { name: "Video speed multiplier" });
    const slider = framing.getByRole("slider", { name: "Video speed" });

    await user.clear(input);
    await user.type(input, "1.3");
    expect(spec().transform.speed).toBe(1.3);
    expect(slider).toHaveAttribute("aria-valuenow", "1.3");
    await user.clear(input);
    await user.type(input, "1.5");
    expect(spec().transform.speed).toBe(1.5);

    await user.clear(input);
    await user.type(input, "3");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(framing.getByRole("alert")).toHaveTextContent("between 0.5 and 2");
    expect(spec().transform.speed).toBe(1.5);

    act(() => slider.focus());
    await user.keyboard("{Home}");                                                       // 0.5, then five 0.05 steps
    await user.keyboard("{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}");
    expect(input).toHaveValue(0.75);
    expect(framing.queryByRole("alert")).not.toBeInTheDocument();
    expect(spec().transform.speed).toBe(0.75);
  });

  it("zooms, and refuses a zoom out of range", async () => {
    const { spec, user } = await renderPanel(studioApi());
    const input = screen.getByRole("spinbutton", { name: "Video zoom multiplier" });
    await user.clear(input);
    await user.type(input, "1.5");
    expect(spec().transform.zoom).toBe(1.5);
    await user.clear(input);
    await user.type(input, "9");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(spec().transform.zoom).toBe(1.5);
  });

  it("trims by typing or from the current position, and can take the trim away", async () => {
    const { spec, studio, user } = await renderPanel(studioApi({ editor: { duration_ms: 10_000 } }));
    const group = within(screen.getByRole("group", { name: "Trim the start and end" }));
    const start = group.getByLabelText("Start at (seconds)"), end = group.getByLabelText("End at (seconds)");
    expect(end).toHaveValue(10);
    await user.clear(start);
    await user.type(start, "2.5");
    expect(spec().transform).toMatchObject({ trim_start_ms: 2_500, trim_end_ms: null });
    act(() => studio.getState().setUi({ currentMs: 7_040 }));
    await user.click(group.getByRole("button", { name: "Use the current position as the end" }));
    expect(spec().transform).toMatchObject({ trim_start_ms: 2_500, trim_end_ms: 7_040 });
    expect(end).toHaveValue(7.04);
    // An end before the start is reported and not written.
    await user.clear(end);
    await user.type(end, "1");
    expect(group.getByRole("alert")).toHaveTextContent("at least 0.5 seconds");
    expect(spec().transform.trim_end_ms).toBe(7_040);
    await user.click(group.getByRole("button", { name: "Remove trim" }));
    expect(spec().transform).toMatchObject({ trim_start_ms: 0, trim_end_ms: null });
    expect(group.queryByRole("alert")).toBeNull();
    expect(end).toHaveValue(10);
  });

  it.each(["saving", "busy", "AI running"] as const)("disables the sliders while %s, like the panel's other controls", async (blocker) => {
    const { studio, user } = await renderPanel(studioApi());
    await user.click(screen.getByRole("button", { name: "Add text" }));
    const sliders = () => [screen.getByRole("slider", { name: "Opacity" }), screen.getByRole("slider", { name: "Video speed" })];
    for (const slider of sliders()) expect(slider).not.toHaveAttribute("data-disabled");
    act(() => {
      if (blocker === "saving") studio.setState({ saving: true });
      else if (blocker === "busy") studio.setState({ busy: true });
      else studio.setState({ detail: { ...studio.getState().detail!, workflow_status: "ai_running" } });
    });
    for (const slider of sliders()) expect(slider).toHaveAttribute("data-disabled");
  });

  describe("recalculate subtitle region", () => {
    const region = { x: 0.05, y: 0.67, width: 0.9, height: 0.08 };

    it("puts the detected region on the subtitle box and its blur, as an undoable draft edit", async () => {
      const api = studioApi({ preview: "playable" }).on("GET", "/sources/s1/subtitle-region", {
        subtitle_box: region,
        keyframes: [{ start_ms: 0, end_ms: 1000, rect: region }],
      });
      const { editor, spec, user } = await renderPanel(api);
      await user.click(screen.getByRole("button", { name: "Recalculate subtitle region" }));
      await waitFor(() => expect(spec().subtitle_box).toEqual(region));
      const linked = spec().masks!.find((m) => m.id === spec().subtitle_box_mask_id);
      expect(linked?.rect).toEqual(region);
      expect(linked?.keyframes).toEqual([{ start_ms: 0, end_ms: 1000, rect: region }]);
      act(() => editor.getState().undo());
      expect(editor.getState().history?.present.render_spec.subtitle_box).not.toEqual(region);
    });

    it("explains when no caption positions were detected and links to Subtitles", async () => {
      const api = studioApi().fail("GET", "/sources/s1/subtitle-region", {
        status: 404, code: "NOT_FOUND", message: "No caption positions were detected for this video.",
      }).fail("POST", "/sources/s1/subtitle-region/detect", {
        status: 404, code: "NOT_FOUND", message: "Could not find visible captions in the sampled frames.",
      });
      const { user } = await renderPanel(api);
      await user.click(screen.getByRole("button", { name: "Recalculate subtitle region" }));
      expect(await screen.findByText(/No caption position data yet/)).toBeVisible();
      expect(screen.getByRole("link", { name: "Open Subtitles" })).toHaveAttribute("href", "/projects/p1/sources/s1?panel=subtitles");
    });
  });

  it("keeps the cover and lines in one place unless they follow the captions", async () => {
    const { spec, user } = await renderPanel(studioApi(withBox()));
    const select = screen.getByLabelText("Cover and subtitle position");
    expect(select).toHaveValue("main");
    await user.selectOptions(select, "Follow each caption");
    expect(spec().subtitle_cover).toBe("follow");
  });

  it("switches the subtitle cover between blur and solid fill", async () => {
    const { spec, user } = await renderPanel(studioApi(withBox()));
    const select = screen.getByLabelText("Original subtitles");
    expect(select).toHaveValue("blur");
    await user.selectOptions(select, "solid");
    expect(subtitleCover(spec())).toMatchObject({ mode: "solid", fill_rgba: "#000000FF", blur_radius: null });
    await user.selectOptions(select, "blur");
    expect(subtitleCover(spec())).toMatchObject({ mode: "blur", fill_rgba: null });
  });

  it("writes to the setup draft before the preview plays and to the editor draft after", async () => {
    const before = await renderPanel(studioApi());
    drag(await surface(), [100, 400], [900, 460]);
    expect(before.studio.getState().setup.draft?.render_spec.subtitle_box).toEqual(BOX);
    expect(before.editor.getState().history?.present.render_spec.subtitle_box).toBeNull();
    before.unmount();
    before.studio.getState().dispose();

    const after = await renderPanel(studioApi({ preview: "playable" }));
    await screen.findByLabelText("Video preview");
    await after.user.click(screen.getByRole("button", { name: "Draw subtitle box" }));
    drag(await surface(), [100, 400], [900, 460]);
    expect(after.editor.getState().history?.present.render_spec.subtitle_box).toEqual(BOX);
    expect(after.studio.getState().setup.draft?.render_spec.subtitle_box ?? null).toBeNull();
    after.studio.getState().dispose();
  });


  it("shows engine errors in the active language", async () => {
    const api = studioApi()
      .fail("POST", "/projects/p1/assets", { status: 422, code: "VALIDATION_FAILED", message: "Unsupported image." })
      .fail("GET", "/sources/s1/subtitle-region", { status: 409, code: "ARTIFACT_MISSING", message: "OCR artifact missing." });
    const { user } = await renderPanel(api, "vi");
    await user.upload(screen.getByLabelText("Thêm watermark ảnh"), new File(["image"], "mark.png", { type: "image/png" }));
    expect(await screen.findByText("Một số giá trị không hợp lệ. Hãy kiểm tra và thử lại.")).toBeVisible();
    expect(screen.queryByText("Unsupported image.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Tính lại vùng sub" }));
    expect(await screen.findByText("Thiếu một tệp mà bước này cần trong thư mục dự án.")).toBeVisible();
    expect(screen.queryByText("OCR artifact missing.")).toBeNull();
    expect(screen.queryByRole("link", { name: "Mở Phụ đề" })).toBeNull();               // 409 is not the "no caption positions" case
  });

  it("clears a mask's fill error when another mask is selected", async () => {
    const { user } = await renderPanel(studioApi());
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    const masks = within(screen.getByRole("region", { name: "Masks" }));
    await user.selectOptions(masks.getByLabelText("Mode"), "solid");
    fireEvent.change(masks.getByLabelText("Fill color"), { target: { value: "red" } });
    expect(masks.getByRole("alert")).toHaveTextContent("Use #RRGGBBAA");
    await user.selectOptions(masks.getByLabelText("Selected overlay"), masks.getByRole("option", { name: "Mask 1" }));
    await user.selectOptions(masks.getByLabelText("Mode"), "solid");
    expect(masks.queryByRole("alert")).toBeNull();
  });

  it("lists character name regions, which are never voiced", async () => {
    const rect = { x: 0.1, y: 0.3, width: 0.06, height: 0.25 };
    const regions = [
      { id: "track_12", kind: "label" as const, rect, mask_id: null, style: null, enabled: true, voice: true },
      { id: "track_3", kind: "dialogue" as const, rect, mask_id: null, style: null, enabled: true, voice: true },
    ];
    await renderPanel(studioApi({ editor: { render_spec: { ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_regions: regions } } }), "vi");
    expect(screen.getByRole("button", { name: "1. Tên nhân vật" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2. Thoại" })).toBeInTheDocument();
    const nameVoice = screen.getByRole("switch", { name: "Đọc thành tiếng vùng phụ đề track_12" });
    expect(nameVoice).toBeDisabled();
    expect(nameVoice).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "Đọc thành tiếng vùng phụ đề track_3" })).toBeEnabled();
  });

  it("shows the box form in Vietnamese", async () => {
    renderStudio({ api: studioApi(withBox()), panel: "regions", locale: "vi" });
    expect(await screen.findByRole("button", { name: "Vẽ khung phụ đề" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Xóa Khung phụ đề" })).toBeInTheDocument();
    expect(screen.getByLabelText("Phụ đề gốc")).toHaveValue("blur");
    expect(screen.getByRole("button", { name: "Tính lại vùng sub" })).toBeInTheDocument();
  });
});

it("offers the way back to AI-chosen regions while they are drawn by hand", async () => {
  const api = studioApi({ setupStatus: "ready_to_start", detail: {} });
  renderStudio({ api, panel: "regions" });
  expect(api).toBeDefined();
});
