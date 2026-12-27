import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
    expect(screen.getByText("No voice yet")).toBeVisible();
  });
  /** A video whose original speech is replaced: its separated background is ready. */
  function separated(voice: string | null, music_mode: "background_only" | "background_plus_vocals" = "background_only", mode: "output" | "source" = "output") {
    const p = props({ mode });
    p.draft = { ...p.draft, render_spec: { ...p.draft.render_spec, audio: { ...p.draft.render_spec.audio, music_mode } } };
    p.manifest.voice_track = { engine_changed: false, artifact_id: voice, state: voice ? "current" : "missing" };
    p.manifest.separation = { background_artifact_id: "bg", vocals_artifact_id: "vocals" } as typeof p.manifest.separation;
    return p;
  }
  it("plays the original sound until there is a voice to replace the speech", async () => {
    const { container, rerender } = render(bridge(<VideoCanvas {...separated(null)} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video).toHaveAttribute("src"));
    expect(video.muted).toBe(false);
    expect(screen.queryByLabelText("Background audio")).toBeNull();
    // With the voice there, only the background is left of the original.
    rerender(bridge(<VideoCanvas {...separated("voice")} />));
    expect(await screen.findByLabelText("Background audio")).toBeInTheDocument();
    expect(video.muted).toBe(true);
  });
  it("keeps the kept-speech mix audible for tuning before there is a voice", async () => {
    render(bridge(<VideoCanvas {...separated(null, "background_plus_vocals")} />));
    expect(await screen.findByLabelText("Original vocals")).toBeInTheDocument();
  });
  const lineless = "[Script Info]\nPlayResX: 1920\n[Events]\nFormat: Layer, Start, End, Style, Text\n";
  it("puts no subtitle canvas over a video that has no lines yet", async () => {
    const { container, rerender } = render(bridge(<VideoCanvas {...props({ ass: lineless })} />));
    await waitFor(() => expect(container.querySelector("video")).toHaveAttribute("src"));
    expect(container.querySelector("canvas")).toBeNull();
    rerender(bridge(<VideoCanvas {...props()} />));
    await waitFor(() => expect(container.querySelector("canvas")).not.toBeNull());
  });
  it("cuts the crop with a box around the video, mirrors only the edited view and keeps the same player", async () => {
    // The left third of the frame.
    const p = props();
    p.geometry = { ...p.geometry!, crop_x: 0, crop_width: 640, output_width: 640, content_width: 640 };
    p.draft = { ...p.draft, render_spec: { ...p.draft.render_spec, transform: { ...p.draft.render_spec.transform, mirror: true } } };
    const { container, rerender } = render(bridge(<VideoCanvas {...p} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    const box = video.parentElement!;
    expect(box.dataset.layer).toBe("video");
    expect(box).toHaveClass("overflow-hidden");
    expect(box.style.transform).toBe("scaleX(-1)");
    expect(video.style.clipPath).toBe("");
    expect(parseFloat(video.style.width)).toBeCloseTo(parseFloat(box.style.width) * 3);
    expect(parseFloat(video.style.left)).toBeCloseTo(0);
    rerender(bridge(<VideoCanvas {...p} mode="source" />));
    expect(container.querySelector("video")).toBe(video);
    expect(box.style.transform).toBe("");
    expect(video.style.width).toBe(box.style.width);
  });
  it("plays added music in the edited view only, at its own volume", async () => {
    const p = props();
    p.draft = { ...p.draft, render_spec: { ...p.draft.render_spec, audio: { ...p.draft.render_spec.audio, music_artifact_id: "song", music_volume: 0.4 } } };
    const { rerender } = render(bridge(<VideoCanvas {...p} />));
    const music = (await screen.findByLabelText("Added music")) as HTMLAudioElement;
    expect(music).toHaveAttribute("src", "asset://song");
    expect(music.loop).toBe(true);
    await waitFor(() => expect(music.volume).toBeCloseTo(0.4));
    expect(music.playbackRate).toBe(1);
    rerender(bridge(<VideoCanvas {...p} mode="source" />));
    expect(screen.queryByLabelText("Added music")).toBeNull();
  });
  it("plays only the part a trim keeps, and all of it in the original view", async () => {
    const p = props();
    p.draft = { ...p.draft, base: { ...p.draft.base, duration_ms: 10_000 },
      render_spec: { ...p.draft.render_spec, transform: { ...p.draft.render_spec.transform, trim_start_ms: 2_000, trim_end_ms: 6_000 } } };
    const { container, rerender } = render(bridge(<VideoCanvas {...p} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    let paused = true;
    Object.defineProperty(video, "paused", { configurable: true, get: () => paused });
    const pause = vi.spyOn(video, "pause").mockImplementation(() => { paused = true; });
    const play = () => { paused = false; act(() => { video.dispatchEvent(new Event("play")); }); };
    play();
    expect(video.currentTime).toBe(2);
    video.currentTime = 6.1;
    act(() => { video.dispatchEvent(new Event("timeupdate")); });
    expect(pause).toHaveBeenCalled();
    expect(video.currentTime).toBe(6);
    play();
    expect(video.currentTime).toBe(2);
    paused = true;
    rerender(bridge(<VideoCanvas {...p} mode="source" />));
    video.currentTime = 9;
    play();
    expect(video.currentTime).toBe(9);
  });
  it("opens at the kept part and says when a paused position is in a part that is cut", async () => {
    const p = props();
    p.draft = { ...p.draft, base: { ...p.draft.base, duration_ms: 10_000 },
      render_spec: { ...p.draft.render_spec, transform: { ...p.draft.render_spec.transform, trim_start_ms: 2_000, trim_end_ms: 6_000 } } };
    const { container, rerender } = render(bridge(<VideoCanvas {...p} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video).toHaveAttribute("src"));
    fireEvent.loadedMetadata(video);
    fireEvent.loadedData(video);
    expect(video.currentTime).toBe(2);
    const at = (s: number) => { video.currentTime = s; fireEvent.timeUpdate(video); };
    const notice = () => screen.queryByText("This part is cut: it is not in the exported video");
    for (const [s, cut] of [[2, false], [6, false], [1, true], [8, true]] as const) {
      at(s);
      expect(notice() !== null).toBe(cut);
    }
    rerender(bridge(<VideoCanvas {...p} mode="source" />));
    expect(notice()).toBeNull();
  });
  it("the original view plays the untouched original sound, without the voice", async () => {
    const { container } = render(bridge(<VideoCanvas {...separated("voice", "background_only", "source")} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video).toHaveAttribute("src"));
    expect(video.muted).toBe(false);
    expect(video.volume).toBe(1);
    expect(container.querySelector("audio")).toBeNull();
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

it("covers each caption where it is instead of the box", () => {
  const g = { source_width: 320, source_height: 240, crop_x: 0, crop_y: 0,
    crop_width: 320, crop_height: 240, output_width: 320, output_height: 240,
    content_x: 0, content_y: 0, content_width: 320, content_height: 240 };
  const rect = { x: .1, y: .5, width: .8, height: .08 };
  const { container } = render(<SourceOverlay {...{ geometry: g, projectId: "proj", selectedId: null, watermarks: [], onSelect: vi.fn(),
    onMaskChange: vi.fn(), onWatermarkChange: vi.fn(), layout: computeStageLayout(g, false, { width: 320, height: 240 }, "output"),
    masks: [{ id: "mask", rect, mode: "blur" as const, blur_radius: 12, enabled: true, keyframes: [],
      captions: [{ start_ms: 1000, end_ms: 2000, rect: { ...rect, y: .1, height: .1 } }, { start_ms: 3000, end_ms: 4000, rect }] }] }} positionMs={1500} />);
  const covers = container.querySelectorAll<HTMLElement>("[data-cover-caption]");
  expect(covers).toHaveLength(1);
  expect(parseFloat(covers[0]!.style.top)).toBeCloseTo(15.6);   // 10% of 240, less the export's margin
  expect(screen.queryByRole("button", { name: "Mask mask" })).toBeNull();
});
