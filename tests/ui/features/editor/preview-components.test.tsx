import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { BridgeProvider, type NativeBridge } from "@/app/providers";
import {
  SubtitleLayer,
  type CreateSubtitleRenderer,
  type SubtitleRenderer,
} from "@/features/editor/preview/SubtitleLayer";
import { SourceOverlay } from "@/features/editor/preview/OverlayLayer";
import { computeStageLayout } from "@/features/editor/preview/geometry";
import { VideoCanvas } from "@/features/editor/preview/VideoCanvas";
import { draftFromState } from "@/features/editor/model";
import { ApproximationNotice } from "@/features/editor/ApproximationNotice";
import { createEditorStore } from "@/features/editor/store";
import type { EditorPersistence } from "@/features/editor/project-persistence";
import { createMockApi } from "../../support/mock-api";
import { fixtureEditorState, fixturePreview } from "./fixtures";

function rendererFactory() {
  const instances: Array<
    SubtitleRenderer & {
      setTrack: ReturnType<typeof vi.fn>;
      destroy: ReturnType<typeof vi.fn>;
    }
  > = [];
  const create: CreateSubtitleRenderer = vi.fn(() => {
    const renderer = {
      setTrack: vi.fn(),
      setTime: vi.fn(),
      resize: vi.fn(),
      destroy: vi.fn(),
    };
    instances.push(renderer);
    return renderer;
  });
  return { create, instances };
}

function native(): NativeBridge {
  return {
    pickDirectory: async () => null,
    pickVideoFiles: async () => [],
    revealInFolder: async () => undefined,
    requestMediaUrl: async (_project, artifact) => `asset://${artifact}`,
    onCloseRequested: async () => () => undefined,
    destroyWindow: async () => undefined,
  };
}

function bridge(children: React.ReactNode) {
  return <BridgeProvider native={native()}>{children}</BridgeProvider>;
}

describe("subtitle preview lifecycle", () => {
  it("creates one renderer, passes ASS and replaces the track without leaking on unmount", async () => {
    const fake = rendererFactory();
    const video = document.createElement("video");
    const { rerender, unmount } = render(
      bridge(
        <SubtitleLayer
          ass={"[Script Info]\nA"}
          fonts={{ noto: "asset://font" }}
          fallbackFont="Noto"
          video={video}
          box={{ x: 0, y: 0, width: 320, height: 180 }}
          createRenderer={fake.create}
        />,
      ),
    );
    await waitFor(() => expect(fake.create).toHaveBeenCalledOnce());
    expect(fake.create).toHaveBeenCalledWith(expect.any(HTMLCanvasElement), {
      ass: "[Script Info]\nA",
      fonts: { noto: "asset://font" },
      fallbackFont: "Noto",
    });
    rerender(
      bridge(
        <SubtitleLayer
          ass={"[Script Info]\nB"}
          fonts={{ noto: "asset://font" }}
          fallbackFont="Noto"
          video={video}
          box={{ x: 0, y: 0, width: 320, height: 180 }}
          createRenderer={fake.create}
        />,
      ),
    );
    await waitFor(() =>
      expect(fake.instances[0].setTrack).toHaveBeenCalledWith(
        "[Script Info]\nB",
      ),
    );
    unmount();
    expect(fake.instances[0].destroy).toHaveBeenCalledOnce();
  });
});

describe("video preview composition", () => {
  function props(
    overrides: Partial<React.ComponentProps<typeof VideoCanvas>> = {},
  ) {
    const state = fixtureEditorState();
    const draft = draftFromState(state);
    draft.render_spec.audio = {
      ...draft.render_spec.audio,
      original_volume: 0.25,
      voice_volume: 1.8,
    };
    draft.render_spec.transform = {
      ...draft.render_spec.transform,
      speed: 1.5,
    };
    const manifest = fixturePreview(state, {
      playback: { artifact_id: "playback", kind: "source", sha256: "a" },
      voice_track: { engine_changed: false, artifact_id: "voice", state: "current" },
      geometry: {
        source_width: 1920,
        source_height: 1080,
        crop_x: 0,
        crop_y: 0,
        crop_width: 1920,
        crop_height: 1080,
        output_width: 1920,
        output_height: 1080,
        content_x: 0,
        content_y: 0,
        content_width: 1920,
        content_height: 1080,
      },
    });
    return {
      projectId: state.project_id,
      manifest,
      draft,
      ass: "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Xin chào",
      geometry: manifest.geometry,
      mode: "output" as const,
      renderedArtifactId: null,
      selectedOverlayId: null,
      onSelectOverlay: vi.fn(),
      onMaskChange: vi.fn(),
      onWatermarkChange: vi.fn(),
      onTime: vi.fn(),
      createRenderer: rendererFactory().create,
      ...overrides,
    };
  }
  it("keeps the source clock at the configured speed and caps voice volume at 100%", async () => {
    const { container } = render(bridge(<VideoCanvas {...props()} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video.playbackRate).toBe(1.5));
    expect(video.volume).toBeCloseTo(0.25);
    const voice = (await screen.findByLabelText(
      "Vietnamese voice",
    )) as HTMLAudioElement;
    await waitFor(() => expect(voice.volume).toBe(1));
  });
  it("does not mount preview audio or subtitle overlays for a rendered artifact", async () => {
    const { container } = render(
      bridge(<VideoCanvas {...props({ renderedArtifactId: "rendered" })} />),
    );
    await waitFor(() =>
      expect(container.querySelector("video")).toHaveAttribute(
        "src",
        "asset://rendered",
      ),
    );
    expect(container.querySelector("audio")).toBeNull();
    expect(screen.queryByLabelText("Subtitles")).toBeNull();
    expect(container.querySelector("video")?.volume).toBe(1);
  });
  it("shows a visible unavailable voice state when no voice artifact exists", () => {
    const p = props();
    p.manifest.voice_track = { engine_changed: false, artifact_id: null, state: "missing" };
    render(bridge(<VideoCanvas {...p} />));
    expect(screen.getByText("Voice preview unavailable")).toBeVisible();
  });
});


it("moves the OCR cover with source time and hides it in gaps", () => {
  const g = { source_width: 320, source_height: 240, crop_x: 0, crop_y: 0,
    crop_width: 320, crop_height: 240, output_width: 320, output_height: 240,
    content_x: 0, content_y: 0, content_width: 320, content_height: 240 };
  const top = { x: .1, y: .5, width: .8, height: .08 };
  const bottom = { ...top, y: .72 };
  const props = { geometry: g, layout: computeStageLayout(g, false, { width: 320, height: 240 }, "output"),
    projectId: "proj", selectedId: null, watermarks: [], onSelect: vi.fn(),
    onMaskChange: vi.fn(), onWatermarkChange: vi.fn(), masks: [{ id: "mask", rect: top,
      mode: "blur" as const, blur_radius: 12, enabled: true,
      keyframes: [{ start_ms: 1000, end_ms: 2000, rect: top },
        { start_ms: 4000, end_ms: 5000, rect: bottom }] }] };
  const { rerender } = render(<SourceOverlay {...props} positionMs={1500} />);
  expect(screen.getByRole("button", { name: "Mask mask" })).toHaveStyle({ top: "120px" });
  rerender(<SourceOverlay {...props} positionMs={2000} />);
  expect(screen.queryByRole("button", { name: "Mask mask" })).toBeNull();
  rerender(<SourceOverlay {...props} positionMs={4500} />);
  expect(screen.getByRole("button", { name: "Mask mask" })).toHaveStyle({ top: "172.79999999999998px" });
  rerender(<SourceOverlay {...props} masks={props.masks.map(m => ({ ...m, enabled: false }))} positionMs={4500} />);
  expect(screen.queryByRole("button", { name: "Mask mask" })).toBeNull();
});

describe("ApproximationNotice voice engine", () => {
  async function noticeFor(voiceTrack: Record<string, unknown>) {
    const state = fixtureEditorState();
    state.dependencies.voice_track = voiceTrack as never;
    const persistence: EditorPersistence = {
      load: async () => state, loadPreview: async () => fixturePreview(state), save: vi.fn(), stash: vi.fn(), readStash: () => null,
      clearStash: vi.fn(), readUnsupportedStash: () => null, clearUnsupportedStash: vi.fn(),
    };
    const store = createEditorStore({ persistence, sourceId: state.source_id });
    await store.getState().load();
    render(<ApproximationNotice store={store} api={createMockApi()} projectId="proj-1" sourceId="src-1" />);
    return store;
  }
  it("tells the user the voice needs regenerating after an engine change", async () => {
    const store = await noticeFor({ state: "current", artifact_id: "track", engine_changed: true });
    expect(screen.getByText("Voice cần gen lại")).toBeVisible();
    store.getState().dispose();
  });
  it("stays quiet while the voice engine is unchanged", async () => {
    const store = await noticeFor({ state: "current", artifact_id: "track", engine_changed: false });
    expect(screen.queryByText("Voice cần gen lại")).toBeNull();
    store.getState().dispose();
  });
});
