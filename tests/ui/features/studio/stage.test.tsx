import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import type { StoreApi } from "zustand";
import { BridgeProvider } from "@/app/providers";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { createEditorStore } from "@/features/editor/store";
import { upsertMask } from "@/features/editor/model";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { createStudioStore, type StudioState } from "@/features/studio/studio-store";
import { StudioProvider } from "@/features/studio/StudioContext";
import { Stage } from "@/features/studio/Stage";
import { StageStatus } from "@/features/studio/StageStatus";
import { ExportMenu } from "@/features/studio/ExportMenu";
import { readTimelineSide } from "@/features/studio/timeline-side";
import { boxesFromSpec, SAMPLE_LINE } from "@/features/sources/video-setup-model";
import { writeBoxes } from "@/features/studio/setup-boxes";
import { clearPlacementInputs, reportImageSize } from "@/features/editor/preview/watermark-measure";
import type { Watermark } from "@/lib/api/types";
import type { MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { fixtureEditorState } from "../editor/fixtures";
import { openExport, renderStudio, studioApi } from "./support";

const resetStores = () => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); };
beforeEach(resetStores);

function drag(el: Element, from: [number, number], to: [number, number]) {
  fireEvent.pointerDown(el, { clientX: from[0], clientY: from[1], pointerId: 1, button: 0 });
  fireEvent.pointerMove(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
  fireEvent.pointerUp(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
}

/** The stage, its status strip and the Export menu over loaded stores, so a test can set `ui.draw` the way the Regions panel's draw buttons do. */
async function renderStage(api: MockApi) {
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1"), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  const player = { current: null as VideoCanvasHandle | null };
  const value = { api, projectId: "p1", sourceId: "s1", studio, editor, player, panel: "regions" as const, setPanel: () => undefined };
  const view = render(<BridgeProvider native={createFakeNative()}><MemoryRouter><StudioProvider value={value}>
    <ExportMenu /><Stage /><StageStatus />
  </StudioProvider></MemoryRouter></BridgeProvider>);
  return { ...view, studio, editor, user: userEvent.setup() };
}

type Blocker = "saving" | "busy" | "AI running";
const BLOCKERS: Blocker[] = ["saving", "busy", "AI running"];
/** Puts the studio in one of the states where nothing on the stage may be edited or queued. */
function block(studio: StoreApi<StudioState>, blocker: Blocker) {
  act(() => {
    if (blocker === "saving") studio.setState({ saving: true });
    else if (blocker === "busy") studio.setState({ busy: true });
    else studio.setState({ detail: { ...studio.getState().detail!, workflow_status: "ai_running" } });
  });
}
const MASK = { id: "m9", rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.2 }, mode: "blur" as const, blur_radius: 12, fill_rgba: null, enabled: true };

describe("studio stage", () => {
  it("uses the frame picker and region editor until the preview can play", async () => {
    renderStudio({ api: studioApi({ preview: "none" }) });
    expect(await screen.findByTestId("region-surface")).toBeInTheDocument();
    expect(screen.queryByLabelText("Video preview")).toBeNull();
    expect(screen.queryByRole("button", { name: "Show original" })).toBeNull();
  });
  it("uses the video canvas once the preview plays, with the source ↔ edited toggle", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }) });
    await user.click(await screen.findByRole("button", { name: "Show original" }));
    expect(screen.getByRole("button", { name: "Show edited" })).toBeInTheDocument();
  });
  it("keeps the same video element across panel changes", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }) });
    const video = await screen.findByLabelText("Video preview");
    await user.keyboard("3"); await user.keyboard("4"); await user.keyboard("1");
    expect(screen.getByLabelText("Video preview")).toBe(video);
    expect(video.isConnected).toBe(true);
  });
  it("spins over the black frame until the video's first picture is there", async () => {
    await renderStage(studioApi({ preview: "playable" }));
    const video = await screen.findByLabelText("Video preview");
    expect(screen.getByRole("status", { name: "Loading video" })).toBeInTheDocument();
    await waitFor(() => expect(video).toHaveAttribute("src"));
    expect(screen.getByRole("status", { name: "Loading video" })).toBeInTheDocument();
    fireEvent.loadedData(video);
    expect(screen.queryByRole("status", { name: "Loading video" })).toBeNull();
  });

  it("draw mode over a playable preview keeps the video mounted and returns to playback", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "regions" });
    const video = await screen.findByLabelText("Video preview");
    await user.click(screen.getByRole("button", { name: "Draw subtitle box" }));       // the Regions panel's control; sets ui.draw = "boxes"
    expect(screen.getByTestId("region-surface")).toBeInTheDocument();
    expect(video.isConnected).toBe(true);
    expect(video.closest("[hidden]")).not.toBeNull();
    await user.click(screen.getByRole("button", { name: "Done, back to the video" }));
    expect(screen.queryByTestId("region-surface")).toBeNull();
    expect(screen.getByLabelText("Video preview")).toBe(video);
    expect(video.closest("[hidden]")).toBeNull();
  });
  it("draw mode over a playable preview keeps the video mounted and returns to playback (store-driven)", async () => {
    const { studio, user } = await renderStage(studioApi({ preview: "playable" }));
    const video = await screen.findByLabelText("Video preview");
    act(() => studio.getState().setUi({ draw: "boxes" }));
    expect(screen.getByTestId("region-surface")).toBeInTheDocument();
    expect(video.isConnected).toBe(true);
    expect(video.closest("[hidden]")).not.toBeNull();
    await user.click(screen.getByRole("button", { name: "Done, back to the video" }));
    expect(studio.getState().ui.draw).toBeNull();
    expect(screen.queryByTestId("region-surface")).toBeNull();
    expect(screen.getByLabelText("Video preview")).toBe(video);
    expect(video.closest("[hidden]")).toBeNull();
    studio.getState().dispose();
  });
  it("pauses the video when draw mode hides it (adding a watermark or a box), instead of playing on out of sight", async () => {
    const { studio } = await renderStage(studioApi({ preview: "playable" }));
    const video = await screen.findByLabelText("Video preview") as HTMLVideoElement;
    Object.defineProperty(video, "paused", { configurable: true, get: () => false });
    const pause = vi.spyOn(video, "pause").mockImplementation(() => undefined);
    expect(pause).not.toHaveBeenCalled();
    act(() => studio.getState().setUi({ draw: "boxes" }));
    expect(pause).toHaveBeenCalled();
    studio.getState().dispose();
  });
  it("pauses the video when the studio is left", async () => {
    const { unmount, studio } = await renderStage(studioApi({ preview: "playable" }));
    const video = await screen.findByLabelText("Video preview") as HTMLVideoElement;
    Object.defineProperty(video, "paused", { configurable: true, get: () => false });
    const pause = vi.spyOn(video, "pause").mockImplementation(() => undefined);
    unmount();
    expect(pause).toHaveBeenCalled();
    studio.getState().dispose();
  });
  it("leaves draw mode with Escape", async () => {
    const { studio, user } = await renderStage(studioApi({ preview: "playable" }));
    await screen.findByLabelText("Video preview");
    act(() => studio.getState().setUi({ draw: "boxes" }));
    expect(screen.getByRole("button", { name: "Done, back to the video" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(studio.getState().ui.draw).toBeNull();
    expect(screen.queryByRole("button", { name: "Done, back to the video" })).toBeNull();
    studio.getState().dispose();
  });
  it("draws the subtitle box through the studio spec: it replaces the old one, sizes an untouched font and shows the sample", async () => {
    const { studio } = await renderStage(studioApi({ preview: "none" }));
    const surface = await screen.findByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    drag(surface, [100, 400], [900, 475]);
    const first = studio.getState().spec();
    expect(first.subtitle_box).toEqual({ x: 0.1, y: 0.8, width: 0.8, height: 0.15 });
    expect(first.subtitle_style.font_size_px).toBe(65);                                  // fontSizeForBox(0.15 × 1080)
    const box = await screen.findByRole("group", { name: "Subtitle box" });
    expect(within(box).getByText(SAMPLE_LINE)).toBeInTheDocument();
    drag(surface, [100, 50], [900, 150]);
    const second = studio.getState().spec();
    expect(second.subtitle_box).toEqual({ x: 0.1, y: 0.1, width: 0.8, height: 0.2 });
    expect(second.subtitle_style.font_size_px).toBe(65);                                 // only the first box sets it
    expect(screen.getAllByRole("group", { name: "Subtitle box" })).toHaveLength(1);
    studio.getState().dispose();
  });
  it("accumulates logo boxes next to the subtitle box", async () => {
    const { studio } = await renderStage(studioApi({ preview: "none" }));
    const surface = await screen.findByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    act(() => studio.getState().setUi({ boxKind: "logo" }));
    drag(surface, [800, 20], [950, 80]);
    drag(surface, [20, 20], [150, 80]);
    expect(studio.getState().spec().masks).toHaveLength(2);
    expect(studio.getState().spec().subtitle_box).toBeNull();
    studio.getState().dispose();
  });
  it("shows the timeline empty-state before subtitles exist and the docked timeline after", async () => {
    const empty = renderStudio({ api: studioApi({ editor: { segments: [] } }) });
    expect(await screen.findByText("No subtitles yet")).toBeInTheDocument();
    await empty.user.click(screen.getByRole("button", { name: "Open Subtitles" }));
    expect(empty.location()).toBe("/projects/p1/sources/s1?panel=subtitles");
    empty.unmount();
    resetStores();                                                                        // the connection store keeps the first api
    renderStudio({ api: studioApi() });
    expect(await screen.findByRole("grid", { name: "Subtitles" })).toBeInTheDocument();   // SubtitleTimeline.tsx:124; the default panel is Regions, so this is the timeline
    expect(screen.queryByText("No subtitles yet")).toBeNull();
  });
  it("disables Render preview and Export full video while the draft is dirty", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable" }), panel: "subtitles" });
    const clean = await openExport(user);
    expect(clean.getByRole("menuitem", { name: "Render preview" })).not.toHaveAttribute("aria-disabled");
    expect(clean.getByRole("menuitem", { name: "Export full video" })).not.toHaveAttribute("aria-disabled");
    await user.keyboard("{Escape}");
    fireEvent.change(screen.getByLabelText("Translated text"), { target: { value: "Đổi" } });
    const dirty = await openExport(user);
    expect(dirty.getByRole("menuitem", { name: "Render preview" })).toHaveAttribute("aria-disabled", "true");
    expect(dirty.getByRole("menuitem", { name: "Export full video" })).toHaveAttribute("aria-disabled", "true");
    expect(dirty.getAllByText("Save your changes first.")).toHaveLength(2);
  });
  it("disables the video actions while a render job is pending", async () => {
    const api = studioApi({ preview: "playable", detail: { jobs: [fx.job({ id: "j1", kind: "render", state: "running" })] } });
    const { user } = renderStudio({ api });
    const menu = await openExport(user);
    expect(menu.getByRole("menuitem", { name: "Render preview" })).toHaveAttribute("aria-disabled", "true");
    expect(menu.getByRole("menuitem", { name: "Export full video" })).toHaveAttribute("aria-disabled", "true");
  });
  it("exports the full video from the Export menu without a preview gate", async () => {
    const api = studioApi({ preview: "none" }).on("POST", "/sources/s1/render", { job_id: "final", snapshot_id: "snap", job_revision: 1 });
    const { user } = renderStudio({ api });
    await user.click((await openExport(user)).getByRole("menuitem", { name: "Export full video" }));
    expect(await screen.findByText("Full video export queued.")).toBeVisible();
    expect(api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/render")?.body)
      .toEqual({ expected_editor_revision: 4, voice_artifact_ids: null });
  });
  it("frame picker labels follow the locale", async () => {
    renderStudio({ api: studioApi({ preview: "none" }), locale: "vi" });
    expect(await screen.findByRole("slider", { name: "Thời điểm khung hình" })).toBeInTheDocument();
    expect(screen.getByText("Chọn khung hình có phụ đề để đặt các khung. Việc này chỉ đổi khung hình xem trước.")).toBeInTheDocument();
    expect(screen.queryByRole("slider", { name: "Frame time" })).toBeNull();
    expect(screen.queryByText(/Choose a frame with visible subtitles/)).toBeNull();
  });
  const voiceTrack = (engine_changed: boolean) => {
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    return { dependencies: { ...base.dependencies, voice_track: { state: "current" as const, artifact_id: "track", engine_changed } } };
  };
  it("tells the user the voice needs regenerating after an engine change", async () => {
    renderStudio({ api: studioApi({ preview: "playable", editor: voiceTrack(true) }) });
    expect(await screen.findByText("Voice needs regenerating")).toBeVisible();
  });
  it("stays quiet while the voice engine is unchanged", async () => {
    renderStudio({ api: studioApi({ preview: "playable", editor: voiceTrack(false) }) });
    await screen.findByLabelText("Video preview");
    expect(screen.queryByText("Voice needs regenerating")).toBeNull();
  });
  it.each(BLOCKERS)("stops box edits while %s: no drawing, no new selection", async (blocker) => {
    const { studio } = await renderStage(studioApi({ preview: "none" }));
    const surface = await screen.findByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    block(studio, blocker);
    expect(surface.closest("[aria-disabled='true']")).not.toBeNull();
    drag(surface, [100, 400], [900, 475]);
    expect(studio.getState().spec().subtitle_box).toBeNull();
    expect(studio.getState().ui.selectedBoxId).toBeNull();
    studio.getState().dispose();
  });
  it.each(BLOCKERS)("stops canvas mask edits while %s", async (blocker) => {
    const { studio, editor } = await renderStage(studioApi({ preview: "playable" }));
    act(() => editor.getState().apply((d) => upsertMask(d, MASK)));
    const mask = await screen.findByRole("button", { name: "Mask m9" });
    fireEvent.keyDown(mask, { key: "ArrowRight" });                                       // unblocked: the drag lands
    const moved = studio.getState().spec().masks?.find((m) => m.id === "m9")?.rect;
    expect(moved?.x).toBeGreaterThan(0.1);
    block(studio, blocker);
    fireEvent.keyDown(mask, { key: "ArrowRight" });
    expect(studio.getState().spec().masks?.find((m) => m.id === "m9")?.rect).toEqual(moved);
    studio.getState().dispose();
  });
  it.each(BLOCKERS)("disables Render preview and Export full video while %s", async (blocker) => {
    const { studio, user } = await renderStage(studioApi({ preview: "playable" }));
    const menu = await openExport(user);
    expect(menu.getByRole("menuitem", { name: "Render preview" })).not.toHaveAttribute("aria-disabled");
    block(studio, blocker);
    expect(menu.getByRole("menuitem", { name: "Render preview" })).toHaveAttribute("aria-disabled", "true");
    expect(menu.getByRole("menuitem", { name: "Export full video" })).toHaveAttribute("aria-disabled", "true");
    studio.getState().dispose();
  });
  it("keeps the Export menu off until a subtitle is translated", async () => {
    renderStudio({ api: studioApi({ editor: { segments: [] } }) });
    expect(await screen.findByRole("button", { name: "Export" })).toBeDisabled();
  });
  it("seeks and mutes from the bar under the video", async () => {
    const { studio, user } = await renderStage(studioApi({ preview: "playable" }));
    const video = await screen.findByLabelText<HTMLVideoElement>("Video preview");
    const bar = within(screen.getByRole("group", { name: "Playback controls" }));
    fireEvent.keyDown(bar.getByRole("slider", { name: "Seek" }), { key: "End" });
    expect(video.currentTime).toBeGreaterThan(0);
    expect(studio.getState().ui.currentMs).toBe(video.currentTime * 1000);
    await user.click(bar.getByRole("button", { name: "Mute" }));
    expect(video.muted).toBe(true);
    await user.click(bar.getByRole("button", { name: "Unmute" }));
    expect(video.muted).toBe(false);
    studio.getState().dispose();
  });
  it("moves the subtitle list under the video and back, and keeps the choice", async () => {
    const { user } = renderStudio({ api: studioApi() });
    const list = await screen.findByRole("region", { name: "Subtitles" });
    expect(list).toHaveAttribute("data-side", "right");
    await user.click(within(list).getByRole("button", { name: "Move under the video" }));
    expect(list).toHaveAttribute("data-side", "bottom");
    expect(readTimelineSide()).toBe("bottom");
    await user.click(within(list).getByRole("button", { name: "Move beside the video" }));
    expect(readTimelineSide()).toBe("right");
  });
  it("keeps draw mode when Escape is pressed in a text field", async () => {
    const { studio } = await renderStage(studioApi({ preview: "playable" }));
    await screen.findByLabelText("Video preview");
    act(() => studio.getState().setUi({ draw: "boxes" }));
    const field = document.body.appendChild(document.createElement("input"));
    fireEvent.keyDown(field, { key: "Escape" });
    expect(studio.getState().ui.draw).toBe("boxes");
    field.remove();
    studio.getState().dispose();
  });
});

describe("anchor-placed watermarks on the stage", () => {
  const placed: Watermark = {
    id: "pic", kind: "image", text: null, image_artifact_id: null, rect: { x: 0.1, y: 0.1, width: 0.1, height: 0.1 }, opacity: 1, enabled: true,
    placement: { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 20 },
  };
  // The frame is 1920 x 1080: 20% is 384 wide, 192 high for a 2:1 image; the 3% margins are 57.6 and 32.4.
  const resolved = { x: 1478.4 / 1920, y: 855.6 / 1080, width: 0.2, height: 192 / 1080 };
  async function seeded() {
    clearPlacementInputs();
    const view = await renderStage(studioApi({ preview: "none" }));
    act(() => { view.studio.getState().editSpec((s) => ({ ...s, watermarks: [placed] })); reportImageSize("pic", { width: 200, height: 100 }); });
    return view;
  }

  it("draws the box at the resolved rect", async () => {
    const { studio } = await seeded();
    const surface = await screen.findByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    const box = await screen.findByRole("group", { name: /Watermark/ });
    expect(parseFloat(box.style.left)).toBeCloseTo(resolved.x * 100, 4);
    expect(parseFloat(box.style.top)).toBeCloseTo(resolved.y * 100, 4);
    studio.getState().dispose();
  });

  it("keeps the placement when the boxes come back unmoved and drops it when one is moved", async () => {
    const { studio, editor } = await seeded();
    const stores = { studio, editor };
    const boxes = () => boxesFromSpec(studio.getState().spec()).map((b) => (b.id === "pic" ? { ...b, rect: resolved } : b));
    writeBoxes(stores, boxes(), 1080, "stage:boxes");
    expect(studio.getState().spec().watermarks[0]).toEqual(placed);
    writeBoxes(stores, boxes().map((b) => (b.id === "pic" ? { ...b, rect: { ...resolved, y: 0.5 } } : b)), 1080, "stage:boxes");
    const after = studio.getState().spec().watermarks[0];
    expect(after.placement).toBeNull();
    expect(after.rect).toEqual({ ...resolved, y: 0.5 });
    studio.getState().dispose();
  });
});
