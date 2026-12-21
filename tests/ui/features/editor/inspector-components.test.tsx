import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AudioInspector } from "@/features/editor/AudioInspector";
import { OverlayInspector } from "@/features/editor/OverlayInspector";
import { createEditorStore } from "@/features/editor/store";
import type { EditorPersistence } from "@/features/editor/project-persistence";
import { fixtureEditorState, fixturePreview } from "./fixtures";
import { createMockApi } from "../../support/mock-api";
import { SubtitleInspector } from "@/features/editor/SubtitleInspector";
import { renderWithApi } from "../../support/render-with-api";
import { createFakeNative } from "../../support/fake-native";
import { ApproximationNotice } from "@/features/editor/ApproximationNotice";
import { patchSegment } from "@/features/editor/model";
import { useSyncStore } from "@/features/jobs/sync-store";
import { fx } from "../../support/fixtures";

it("saves pending edits then rebuilds a stale track from existing audio without requesting synthesis", async () => {
  const initial = fixtureEditorState();
  initial.dependencies.voice_track = { engine_changed: false, state: "stale", artifact_id: "old-track" };
  const { store, persistence } = storeFor(initial);
  await store.getState().load();
  store.getState().apply((d) => patchSegment(d, "a", { voice_enabled: false }));
  vi.mocked(persistence.save).mockResolvedValue({ kind: "saved", state: { ...initial, editor_revision: 5 }, idMap: {} });
  const api = createMockApi();
  const pending = api.defer("POST", "/sources/src-1/voice");
  render(<ApproximationNotice store={store} api={api} projectId="proj-1" sourceId="src-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Rebuild voice track" }));
  expect(screen.getByRole("button", { name: "Rebuilding voice…" })).toBeDisabled();
  await waitFor(() => expect(api.calls).toHaveLength(1));
  expect(persistence.save).toHaveBeenCalledOnce();
  expect(api.calls[0]).toMatchObject({ path: "/sources/src-1/voice", body: { expected_editor_revision: 5, segment_ids: [], acknowledge_possible_charge: false } });
  pending.resolve({ job_id: "rebuild-job", segment_ids: [] });
  await waitFor(() => expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeDisabled());
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "rebuild-job", kind: "tts", revision: 2, state: "completed" })); });
  await waitFor(() => expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeEnabled());
  store.getState().dispose();
});

it("regenerates enabled translated segments when the engine changed instead of only assembling old audio", async () => {
  const initial = fixtureEditorState();
  initial.dependencies.voice_track = { engine_changed: true, state: "stale", artifact_id: "old-engine-track" };
  const { store } = storeFor(initial);
  await store.getState().load();
  const api = createMockApi();
  const pending = api.defer("POST", "/sources/src-1/voice");
  render(<ApproximationNotice store={store} api={api} projectId="proj-1" sourceId="src-1" />);
  expect(screen.getByText("Voice cần gen lại")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Regenerate voice" }));
  await waitFor(() => expect(api.calls).toHaveLength(1));
  const ids = initial.segments.filter((s) => s.voice_enabled && s.translated_text?.trim()).map((s) => s.id);
  expect(ids.length).toBeGreaterThan(0);
  expect(api.calls[0]).toMatchObject({ body: { expected_editor_revision: initial.editor_revision, segment_ids: ids, acknowledge_possible_charge: false } });
  pending.resolve({ job_id: "regenerate-job", segment_ids: ids });
  await waitFor(() => expect(screen.getByRole("button", { name: "Regenerate voice" })).toBeDisabled());
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "regenerate-job", kind: "tts", revision: 2, state: "completed" })); });
  await waitFor(() => expect(screen.getByRole("button", { name: "Regenerate voice" })).toBeEnabled());
  store.getState().dispose();
});

function storeFor(overrides: Parameters<typeof fixtureEditorState>[0] = {}) {
  const state = fixtureEditorState(overrides);
  const persistence: EditorPersistence = {
    load: async () => state,
    loadPreview: async () => fixturePreview(state),
    save: vi.fn(),
    stash: vi.fn(),
    readStash: () => null,
    clearStash: vi.fn(),
    readUnsupportedStash: () => null,
    clearUnsupportedStash: vi.fn(),
  };
  const store = createEditorStore({ persistence, sourceId: state.source_id });
  return { store, persistence };
}
it("plays the media artifact rather than requesting the voice database row as a file", async () => {
  const state = fixtureEditorState();
  state.segments[0].voice = { state: "ready", voice_artifact_id: "voice-row", artifact_id: "audio-file", duration_ms: 1000 };
  const { store } = storeFor(state);
  await store.getState().load();
  const requestMediaUrl = vi.fn(async () => "asset://voice.wav");
  renderWithApi(<SubtitleInspector store={store} api={createMockApi()} projectId="proj-1" sourceId="src-1" player={{ current: null }} currentMs={0} />, createMockApi(), createFakeNative({ requestMediaUrl }));
  await waitFor(() => expect(requestMediaUrl).toHaveBeenCalledWith("proj-1", "audio-file"));
  expect(await screen.findByLabelText("Segment voice")).toBeVisible();
  // Listening must not silently approve/reject subtitle text as an audio review.
  expect(screen.queryByRole("button", { name: "Approve voice" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Reject voice" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Play voice" })).toBeNull();
  store.getState().dispose();
});
it("keeps the newly merged subtitle selected instead of jumping to the first line", async () => {
  const { store } = storeFor();
  await store.getState().load();
  store.getState().select({ segmentId: "b" });
  renderWithApi(<SubtitleInspector store={store} api={createMockApi()} projectId="proj-1" sourceId="src-1" player={{ current: null }} currentMs={1500} />, createMockApi());
  fireEvent.click(screen.getByRole("button", { name: "Merge with next" }));
  const selected = store.getState().selection.segmentId;
  expect(store.getState().history?.present.segments.find((s) => s.id === selected)?.translated_text).toBe("hai ba");
  expect(screen.getByRole("textbox", { name: "Translated text" })).toHaveValue("hai ba");
  store.getState().dispose();
});

describe("overlay inspector", () => {
  it("keeps typed video speed and slider in sync while rejecting out-of-range values", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    render(<OverlayInspector store={store} api={createMockApi()} projectId="proj-1" onModeChange={vi.fn()} />);
    const input = screen.getByRole("spinbutton", { name: "Video speed multiplier" });
    const slider = screen.getByRole("slider", { name: "Video speed" });

    await user.clear(input);
    await user.type(input, "1.3");
    expect(store.getState().history?.present.render_spec.transform.speed).toBe(1.3);
    expect(slider).toHaveValue("1.3");
    await user.clear(input);
    await user.type(input, "1.5");
    expect(store.getState().history?.present.render_spec.transform.speed).toBe(1.5);

    await user.clear(input);
    await user.type(input, "3");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("between 0.5 and 2");
    expect(store.getState().history?.present.render_spec.transform.speed).toBe(1.5);

    fireEvent.change(slider, { target: { value: "0.75" } });
    expect(input).toHaveValue(0.75);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(store.getState().history?.present.render_spec.transform.speed).toBe(0.75);
    store.getState().dispose();
  });
  it("adds a default mask, switches crop mode and edits mirror/speed", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    render(
      <OverlayInspector
        store={store}
        api={createMockApi()}
        projectId="proj-1"
        onModeChange={vi.fn()}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Add mask" }));
    expect(store.getState().history?.present.render_spec.masks).toHaveLength(1);
    await user.selectOptions(screen.getByLabelText("Crop preset"), "custom");
    expect(
      store.getState().history?.present.render_spec.transform.crop_preset,
    ).toBe("custom");
    await user.click(screen.getByRole("checkbox", { name: /Mirror/ }));
    expect(store.getState().history?.present.render_spec.transform.mirror).toBe(
      true,
    );
  });
  it("uploads an image watermark using the project asset endpoint", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    const api = createMockApi().on("POST", "/projects/proj-1/assets", {
      id: "wm-1",
      kind: "watermark",
    });
    render(
      <OverlayInspector
        store={store}
        api={api}
        projectId="proj-1"
        onModeChange={vi.fn()}
      />,
    );
    const input = screen.getByLabelText("Add image watermark");
    await user.upload(
      input,
      new File(["image"], "mark.png", { type: "image/png" }),
    );
    expect(
      api.calls.find((c) => c.path === "/projects/proj-1/assets")?.body,
    ).toBeInstanceOf(FormData);
    expect(
      store.getState().history?.present.render_spec.watermarks[0]
        .image_artifact_id,
    ).toBe("wm-1");
  });
});

describe("audio inspector", () => {
  it("disables separated modes without separation and keeps voice/original volumes independent", async () => {
    const { store } = storeFor({
      dependencies: {
        ...fixtureEditorState().dependencies,
        separation: "missing",
      },
    });
    await store.getState().load();
    render(<AudioInspector store={store} />);
    expect(
      screen.getByRole("option", { name: "Background only" }),
    ).toBeDisabled();
    fireEvent.change(screen.getByRole("slider", { name: "Original volume" }), {
      target: { value: "0.4" },
    });
    expect(
      store.getState().history?.present.render_spec.audio.original_volume,
    ).toBe(0.4);
    expect(
      store.getState().history?.present.render_spec.audio.voice_volume,
    ).toBe(1);
    store.getState().dispose();
  });
  it("reveals vocals volume only for background plus vocals when separation is ready", async () => {
    const user = userEvent.setup();
    const { store } = storeFor({
      dependencies: {
        ...fixtureEditorState().dependencies,
        separation: "ready",
      },
    });
    await store.getState().load();
    render(<AudioInspector store={store} />);
    await user.selectOptions(
      screen.getByLabelText("Music mode"),
      "background_plus_vocals",
    );
    expect(screen.getByRole("slider", { name: "Vocals volume" })).toBeVisible();
  });
});

describe("recalculate subtitle region", () => {
  const region = { x: 0.05, y: 0.67, width: 0.9, height: 0.08 };

  it("puts the detected region on the subtitle box and its blur, as an undoable draft edit", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    const sourceId = "src-1";
    const api = createMockApi().on("GET", `/sources/${sourceId}/subtitle-region`, {
      subtitle_box: region,
      keyframes: [{ start_ms: 0, end_ms: 1000, rect: region }],
    });
    render(<OverlayInspector store={store} api={api} projectId="proj-1" sourceId={sourceId} onModeChange={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Tính lại vùng sub" }));
    await waitFor(() => expect(store.getState().history?.present.render_spec.subtitle_box).toEqual(region));
    const spec = store.getState().history!.present.render_spec;
    const linked = spec.masks.find((m) => m.id === spec.subtitle_box_mask_id);
    expect(linked?.rect).toEqual(region);
    expect(linked?.keyframes).toEqual([{ start_ms: 0, end_ms: 1000, rect: region }]);
    store.getState().undo();
    expect(store.getState().history?.present.render_spec.subtitle_box).not.toEqual(region);
  });

  it("explains when no caption positions were detected", async () => {
    const user = userEvent.setup();
    const { store } = storeFor();
    await store.getState().load();
    const api = createMockApi().fail("GET", "/sources/src-x/subtitle-region", {
      status: 404,
      code: "NOT_FOUND",
      message: "No caption positions were detected for this video.",
    }).fail("POST", "/sources/src-x/subtitle-region/detect", {
      status: 404, code: "NOT_FOUND", message: "Could not find visible captions in the sampled frames.",
    });
    render(<OverlayInspector store={store} api={api} projectId="proj-1" sourceId="src-x" onModeChange={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Tính lại vùng sub" }));
    expect(await screen.findByText(/Chưa có dữ liệu vị trí chữ gốc/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Mở OCR extraction" })).toHaveAttribute(
      "href", "#/projects/proj-1/sources/src-x/extraction",
    );
  });
});
