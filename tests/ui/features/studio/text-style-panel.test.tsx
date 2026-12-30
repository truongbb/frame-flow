import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { RenderSpecValue, SubtitleStyle } from "@/lib/api/types";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { createEditorStore } from "@/features/editor/store";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { createStudioStore } from "@/features/studio/studio-store";
import { StudioProvider } from "@/features/studio/StudioContext";
import { TextStylePanel } from "@/features/studio/panels/TextStylePanel";
import type { MockApi } from "../../support/mock-api";
import { renderStudio, studioApi, writes } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.15 };
function renderSpec(style: Partial<SubtitleStyle> = {}, extra: Partial<RenderSpecValue> = {}): RenderSpecValue {
  const spec = structuredClone(DEFAULT_RENDER_SPEC);
  return { ...spec, subtitle_style: { ...spec.subtitle_style, ...style }, ...extra };
}

/** The panel alone over loaded stores, so a test can read the spec it writes. */
async function renderPanel(api: MockApi) {
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1"), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  const player = { current: null as VideoCanvasHandle | null };
  const value = { api, projectId: "p1", sourceId: "s1", studio, editor, player, panel: "text" as const, setPanel: () => undefined };
  const view = render(<StudioProvider value={value}><TextStylePanel /></StudioProvider>);
  const style = () => studio.getState().spec().subtitle_style;
  return { ...view, studio, editor, style, user: userEvent.setup() };
}

describe("text style panel", () => {
  it("edits size, text and outline colours, outline width and background, keeping alpha", async () => {
    const api = studioApi({ editor: { render_spec: renderSpec({ primary_color: "#11223344", outline_color: "#55667788", background_rgba: null }) } });
    const { style, studio, user } = await renderPanel(api);
    fireEvent.change(screen.getByLabelText("Subtitle size (px)"), { target: { value: "60" } });
    expect(style().font_size_px).toBe(60);
    expect(screen.getByLabelText("Subtitle size (px)")).toHaveAccessibleDescription("Applies to every subtitle in this video.");
    fireEvent.change(screen.getByLabelText("Text colour"), { target: { value: "#aabbcc" } });
    expect(style().primary_color).toBe("#AABBCC44");
    fireEvent.change(screen.getByLabelText("Outline colour"), { target: { value: "#ddeeff" } });
    expect(style().outline_color).toBe("#DDEEFF88");
    fireEvent.change(screen.getByLabelText("Outline (px)"), { target: { value: "2.5" } });
    expect(style().outline_px).toBe(2.5);

    expect(screen.queryByLabelText("Background colour")).toBeNull();
    const background = screen.getByRole("switch", { name: "Background behind subtitles" });
    await user.click(background);
    expect(style().background_rgba).toBe("#000000B3");
    expect(background).toBeChecked();
    fireEvent.change(screen.getByLabelText("Background colour"), { target: { value: "#102030" } });
    expect(style().background_rgba).toBe("#102030B3");
    await user.click(background);
    expect(style().background_rgba).toBeNull();
    expect(screen.queryByLabelText("Background colour")).toBeNull();
    studio.getState().dispose();
  });

  it("clamps the size to 8..200", async () => {
    const { style, studio, user } = await renderPanel(studioApi());
    const size = screen.getByLabelText("Subtitle size (px)");
    await user.clear(size);
    await user.type(size, "500");
    expect(style().font_size_px).toBe(200);
    await user.tab();
    expect(size).toHaveValue(200);
    await user.clear(size);
    await user.type(size, "3");
    expect(style().font_size_px).toBe(8);
    await user.tab();
    expect(size).toHaveValue(8);
    // Outline width stays within 0..20 too.
    fireEvent.change(screen.getByLabelText("Outline (px)"), { target: { value: "25" } });
    expect(style().outline_px).toBe(20);
    fireEvent.change(screen.getByLabelText("Outline (px)"), { target: { value: "-1" } });
    expect(style().outline_px).toBe(0);
    studio.getState().dispose();
  });

  it("shows one sample line on the video and brings the real subtitles back", async () => {
    const api = studioApi({ preview: "playable", editor: { render_spec: renderSpec({}, { subtitle_box: BOX }) } });
    const { user } = renderStudio({ api, panel: "text" });
    await screen.findByLabelText("Video preview");
    expect(screen.queryByTestId("region-surface")).toBeNull();
    const drawn = () => (api.calls.filter((c) => c.path === "/sources/s1/preview/ass").at(-1)?.body as { segments: { translated_text: string }[] } | undefined)?.segments.map((s) => s.translated_text);
    await user.click(screen.getByRole("button", { name: "Show sample on the video" }));
    await waitFor(() => expect(drawn()).toEqual(["Phụ đề tiếng Việt mẫu…"]));
    expect(screen.queryByTestId("region-surface")).toBeNull();   // still the video, not the box editor
    await user.click(screen.getByRole("button", { name: "Hide sample" }));
    await waitFor(() => expect(drawn()).not.toContain("Phụ đề tiếng Việt mẫu…"));
    expect(writes(api)).toEqual([]);
  });

  it("sets the background's opacity and a gradient, and drops the gradient with the background", async () => {
    const { user, style } = await renderPanel(studioApi({ editor: { render_spec: renderSpec({ background_rgba: "#102030B3" }) } }));
    screen.getByRole("slider", { name: "Background opacity" }).focus();
    await user.keyboard("{Home}");
    expect(style().background_rgba).toBe("#10203000");
    await user.keyboard("{End}");
    expect(style().background_rgba).toBe("#102030FF");
    await user.selectOptions(screen.getByLabelText("Background style"), "gradient");
    expect(style().background_end_rgba).toBe("#10203000");
    fireEvent.change(screen.getByLabelText("End colour"), { target: { value: "#aabbcc" } });
    expect(style().background_end_rgba).toBe("#AABBCC00");
    await user.selectOptions(screen.getByLabelText("Gradient direction"), "vertical");
    expect(style().background_direction).toBe("vertical");
    await user.click(screen.getByRole("switch", { name: "Background behind subtitles" }));
    expect(style()).toMatchObject({ background_rgba: null, background_end_rgba: null });
  });

  it("coalesces size typing into one undo step", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "text" });
    const size = await screen.findByLabelText("Subtitle size (px)");
    expect(size).toHaveValue(48);
    await user.clear(size);
    await user.type(size, "64");
    await user.tab();
    expect(size).toHaveValue(64);
    const undo = screen.getByRole("button", { name: "Undo" });
    await user.click(undo);
    expect(size).toHaveValue(48);
    expect(undo).toBeDisabled();
  });

  it("sets the text weight from a labelled list", async () => {
    const { user, style, studio } = await renderPanel(studioApi());
    const weight = screen.getByLabelText("Text weight");
    expect(weight).toHaveValue("400");
    expect(screen.getByRole("option", { name: "Regular 400" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Bold 700" })).toBeInTheDocument();
    expect(within(weight).getAllByRole("option")).toHaveLength(9);
    await user.selectOptions(weight, "800");
    expect(style().font_weight).toBe(800);
    expect(weight).toHaveValue("800");
    expect(screen.queryByText(/synthesized bold/)).toBeNull();
    studio.getState().dispose();
  });

  it("warns that an uploaded font file cannot change weight", async () => {
    const { studio } = await renderPanel(studioApi({ editor: { render_spec: renderSpec({ font_artifact_id: "font-1" }) } }));
    expect(screen.getByLabelText("Text weight")).toHaveAccessibleDescription(/synthesized bold/);
    studio.getState().dispose();
  });

  it("sets the background's corners, asking for a radius only when rounded", async () => {
    const { user, style, studio } = await renderPanel(studioApi({ editor: { render_spec: renderSpec({ background_rgba: "#102030B3" }) } }));
    const shapes = within(screen.getByRole("radiogroup", { name: "Background corners" }));
    expect(shapes.getByRole("radio", { name: "Square" })).toBeChecked();
    expect(screen.queryByLabelText("Corner radius (px)")).toBeNull();
    await user.click(shapes.getByRole("radio", { name: "Rounded" }));
    expect(style().background_shape).toBe("rounded");
    const radius = screen.getByLabelText("Corner radius (px)");
    expect(radius).toHaveValue(12);
    fireEvent.change(radius, { target: { value: "24" } });
    expect(style().background_radius_px).toBe(24);
    fireEvent.change(radius, { target: { value: "500" } });
    expect(style().background_radius_px).toBe(200);
    await user.click(shapes.getByRole("radio", { name: "Pill" }));
    expect(style().background_shape).toBe("pill");
    expect(shapes.getByRole("radio", { name: "Pill" })).toBeChecked();
    expect(screen.queryByLabelText("Corner radius (px)")).toBeNull();
    // A gradient background keeps the corner controls.
    await user.selectOptions(screen.getByLabelText("Background style"), "gradient");
    expect(screen.getByRole("radiogroup", { name: "Background corners" })).toBeInTheDocument();
    studio.getState().dispose();
  });

  it("has no corner controls without a background", async () => {
    const { studio } = await renderPanel(studioApi());
    expect(screen.queryByRole("radiogroup", { name: "Background corners" })).toBeNull();
    studio.getState().dispose();
  });

  it("shows the library actions in the panel header, next to the shared style fields", async () => {
    const { studio } = await renderPanel(studioApi());
    const section = screen.getByRole("region", { name: "Subtitle text" });
    const header = section.querySelector("header")!;
    expect(within(header).getByRole("button", { name: "Apply style from library" })).toBeInTheDocument();
    expect(within(header).getByRole("button", { name: "Save this style to the library" })).toBeInTheDocument();
    // The fields stay in the body, and none of them is a position field.
    expect(within(section).getByLabelText("Subtitle size (px)")).toBeInTheDocument();
    expect(within(section).queryByLabelText(/margin|alignment|position/i)).toBeNull();
    studio.getState().dispose();
  });

  it("is translated into Vietnamese", async () => {
    renderStudio({ api: studioApi({ preview: "playable" }), panel: "text", locale: "vi" });
    expect(await screen.findByLabelText("Cỡ chữ phụ đề (px)")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Nền sau phụ đề" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Hiện câu mẫu trên video" })).toBeInTheDocument();
    expect(screen.getByLabelText("Độ đậm chữ")).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Đậm 700" })).toBeInTheDocument();
  });
});
