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
import { draftFromState, stageMasks, type DraftRenderSpec } from "@/features/editor/model";
import { drawnLineRect } from "@/features/editor/preview/cover";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { WatermarkFields } from "@/features/editor/OverlayFields";
import type { Mask, Watermark } from "@/lib/api/types";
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
    notifyOs: async () => undefined,
    openExternalUrl: async () => undefined,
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
  it("keeps the source clock at the configured speed and the balance of levels above 100%", async () => {
    const { container } = render(bridge(<VideoCanvas {...props()} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video.playbackRate).toBe(1.5));
    const voice = (await screen.findByLabelText(
      "Vietnamese voice",
    )) as HTMLAudioElement;
    // The voice is at 180%, which a media element cannot play: both are turned down by 1.8.
    await waitFor(() => expect(voice.volume).toBe(1));
    expect(video.volume).toBeCloseTo(0.25 / 1.8);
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
  it("mixes background, original vocals and voice at their own levels", async () => {
    const p = separated("voice", "background_plus_vocals");
    p.draft.render_spec.audio = { ...p.draft.render_spec.audio, original_volume: 0.5, vocals_volume: 1, voice_volume: 2 };
    render(bridge(<VideoCanvas {...p} />));
    const level = async (name: string) => ((await screen.findByLabelText(name)) as HTMLAudioElement).volume;
    await waitFor(async () => expect([await level("Background audio"), await level("Original vocals"), await level("Vietnamese voice")])
      .toEqual([0.25, 0.5, 1]));
  });
  it("plays the original sound, and says so, while the audio is not separated", async () => {
    const p = separated("voice", "background_plus_vocals");
    p.manifest.separation = null;
    const { container } = render(bridge(<VideoCanvas {...p} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    await waitFor(() => expect(video).toHaveAttribute("src"));
    expect(video.muted).toBe(false);
    expect(screen.getByText("Original sound")).toBeVisible();
  });
  it("hides the original sound badge when the player is muted or its gain is zero", async () => {
    const p = separated(null);
    const { rerender } = render(bridge(<VideoCanvas {...p} />));
    expect(screen.getByText("Original sound")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Mute" }));
    expect(screen.queryByText("Original sound")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Unmute" }));
    p.draft.render_spec.audio = { ...p.draft.render_spec.audio, original_volume: 0 };
    rerender(bridge(<VideoCanvas {...p} />));
    expect(screen.queryByText("Original sound")).toBeNull();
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
    // The fixture's voice is at 180%, so every track is turned down by 1.8.
    await waitFor(() => expect(music.volume).toBeCloseTo(0.4 / 1.8));
    expect(music.playbackRate).toBe(1);
    rerender(bridge(<VideoCanvas {...p} mode="source" />));
    expect(screen.queryByLabelText("Added music")).toBeNull();
  });
  it("stops the video when the preview leaves the page, so it never plays on in the background", async () => {
    const { container, unmount } = render(bridge(<VideoCanvas {...props()} />));
    const video = container.querySelector("video") as HTMLVideoElement;
    Object.defineProperty(video, "paused", { configurable: true, get: () => false });
    const pause = vi.spyOn(video, "pause").mockImplementation(() => undefined);
    unmount();
    expect(pause).toHaveBeenCalled();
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
  // Another mask's keyframe is padded by 0.25 of its glyph height (its own height here) above and below.
  expect(parseFloat(screen.getByRole("button", { name: "Mask mask" }).style.top)).toBeCloseTo(115.2);
  rerender(<SourceOverlay {...props} positionMs={2000} />);
  expect(screen.queryByRole("button", { name: "Mask mask" })).toBeNull();
  rerender(<SourceOverlay {...props} positionMs={4500} />);
  expect(parseFloat(screen.getByRole("button", { name: "Mask mask" }).style.top)).toBeCloseTo(168);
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
  expect(parseFloat(covers[0]!.style.top)).toBeCloseTo(18);   // 10% of 240, less 0.25 of the caption's 0.1 glyph height
  expect(screen.queryByRole("button", { name: "Mask mask" })).toBeNull();
});


// Parity with tests/engine/test_render_plan.py: a 1000 x 1000 frame, so one normalized unit is 1000 px.
describe("the cover matches the export", () => {
  const g = { source_width: 1000, source_height: 1000, crop_x: 0, crop_y: 0, crop_width: 1000, crop_height: 1000,
    output_width: 1000, output_height: 1000, content_x: 0, content_y: 0, content_width: 1000, content_height: 1000 };
  const box = { x: 0.05, y: 0.795, width: 0.9, height: 0.08 };
  const style = { ...DEFAULT_RENDER_SPEC.subtitle_style, background_rgba: "#000000CC", background_shape: "rounded" as const };
  const seg = (start_ms: number, end_ms: number, translated_text: string) =>
    ({ start_ms, end_ms, translated_text, region_id: null as string | null });
  function covers(keyframes: Mask["keyframes"], segments: ReturnType<typeof seg>[], at: number, over: Partial<DraftRenderSpec> = {}, placement = box) {
    const mask: Mask = { id: "mask", rect: placement, mode: "blur", blur_radius: 20, enabled: true, keyframes };
    const spec: DraftRenderSpec = { ...structuredClone(DEFAULT_RENDER_SPEC), masks: [mask], subtitle_box: placement,
      subtitle_box_mask_id: "mask", ...over };
    const masks = stageMasks(spec, segments as never);
    const { container } = render(<SourceOverlay {...{ geometry: g, projectId: "proj", selectedId: null, watermarks: [], onSelect: vi.fn(),
      onMaskChange: vi.fn(), onWatermarkChange: vi.fn(), layout: computeStageLayout(g, false, { width: 1000, height: 1000 }, "output"),
      masks, segments, subtitleStyle: style, subtitleMaskId: "mask", subtitleBox: spec.subtitle_box }} positionMs={at} />);
    return [...container.querySelectorAll<HTMLElement>('[data-cover-caption], [role="button"]')].map((e) => ({
      x: parseFloat(e.style.left), y: parseFloat(e.style.top), w: parseFloat(e.style.width), h: parseFloat(e.style.height) }));
  }
  const chinese = { x: 0.4, y: 0.82, width: 0.2, height: 0.03 };
  const longVi = "Một câu tiếng Việt dài hơn hẳn dòng chữ Trung";

  it("under a line with a background blurs only the caption's own glyphs: the line's box holds them", () => {
    const frames = [{ start_ms: 1000, end_ms: 2000, rect: chinese, glyph_height: 0.03 },
      { start_ms: 3000, end_ms: 4000, rect: chinese, glyph_height: 0.03 }];
    const lines = [seg(1000, 2000, longVi), seg(3000, 4000, "Ừ")];
    for (const at of [1500, 3500]) {
      const [step] = covers(frames, lines, at);
      // 0.3 glyph heights (9 px) each side, 0.25 (7.5 px) above and below, whatever the line.
      expect([step!.x, step!.y, step!.w, step!.h].map((v) => Math.round(v * 2) / 2)).toEqual([391, 812.5, 218, 45]);
    }
    expect(covers(frames, lines, 999)).toEqual([]);   // OCR keyframes already include the lead
    expect(covers(frames, lines, 2000)).toEqual([]);
  });

  it("under bare text is as tall as the Chinese line and as wide as the Vietnamese", () => {
    const bare = { ...style, background_rgba: null };
    const frames = [{ start_ms: 1000, end_ms: 2000, rect: chinese, glyph_height: 0.03 }];
    const line = drawnLineRect(box, longVi, bare, g)!;
    expect(line.width).toBeGreaterThan(chinese.width + 2 * 0.3 * chinese.height);
    const masks = (at: number) => {
      const mask: Mask = { id: "mask", rect: box, mode: "blur", blur_radius: 20, enabled: true, keyframes: frames };
      const spec: DraftRenderSpec = { ...structuredClone(DEFAULT_RENDER_SPEC), masks: [mask], subtitle_box: box, subtitle_box_mask_id: "mask" };
      const segments = [seg(1000, 2000, longVi)];
      const { container } = render(<SourceOverlay {...{ geometry: g, projectId: "proj", selectedId: null, watermarks: [], onSelect: vi.fn(),
        onMaskChange: vi.fn(), onWatermarkChange: vi.fn(), layout: computeStageLayout(g, false, { width: 1000, height: 1000 }, "output"),
        masks: stageMasks(spec, segments as never), segments, subtitleStyle: bare, subtitleMaskId: "mask", subtitleBox: box }} positionMs={at} />);
      return [...container.querySelectorAll<HTMLElement>('[role="button"]')].map((e) => ({
        x: parseFloat(e.style.left), y: parseFloat(e.style.top), w: parseFloat(e.style.width), h: parseFloat(e.style.height) }));
    };
    const [step] = masks(1500);
    expect(step!.w).toBeCloseTo(line.width * 1000, 0);
    expect(step!.h).toBeCloseTo(45, 0);
    expect(step!.y).toBeCloseTo(812.5, 0);
  });

  it("stays on the Chinese caption when the box is moved", () => {
    const moved = { x: 0.05, y: 0.1, width: 0.9, height: 0.08 };
    const [step] = covers([{ start_ms: 1000, end_ms: 2000, rect: chinese, glyph_height: 0.03 }],
      [seg(1000, 2000, "Một câu tiếng Việt dài hơn hẳn")], 1500, { subtitle_box_user_set: true }, moved);
    expect(step!.y).toBeCloseTo(812.5, 0);
    expect(step!.w).toBeCloseTo(218, 0);
  });

  it("covers an unmeasured keyframe at its own rect, padded by its height, 0.5 s longer at both ends", () => {
    const old = [{ start_ms: 1000, end_ms: 2000, rect: chinese }];
    const [step] = covers(old, [], 600);
    expect([step!.x, step!.y, step!.w, step!.h].map((v) => Math.round(v * 2) / 2)).toEqual([391, 812.5, 218, 45]);
    expect(covers(old, [], 400)).toEqual([]);
    expect(covers(old, [], 2400)).toHaveLength(1);
    expect(covers(old, [], 2500)).toEqual([]);
  });

  it("under a background never blurs a box without keyframes whole: around each line, only under its box", () => {
    for (const over of [{ subtitle_style: style }, { subtitle_style: style, subtitle_box_user_set: true }]) {
      const lines = [seg(1000, 2000, "Ừ")];
      const width = drawnLineRect(box, "Ừ", style, g)!.width * 1000;
      for (const at of [600, 1500, 2400]) {
        const shown = covers([], lines, at, over);
        expect(shown).toHaveLength(1);
        expect(shown[0]!.w).toBeCloseTo(width, 0);
      }
      expect(covers([], lines, 2600, over)).toEqual([]);
    }
  });

  it("gives an unplaced caption with no line a caption-sized band in the middle of the box", () => {
    const frames = [{ start_ms: 1000, end_ms: 2000, rect: chinese, glyph_height: 0.03 }, { start_ms: 4000, end_ms: 5000, rect: box }];
    const [band] = covers(frames, [], 4500);
    expect(band!.w).toBeCloseTo(218, 0);
    expect(band!.x + band!.w / 2).toBeCloseTo(500, 0);
  });

  it("cuts a cover whose caption place is unknown to the background box of the line over it", () => {
    const old = [{ start_ms: 1000, end_ms: 2000, rect: box }];   // an old save: the box itself
    const line = drawnLineRect(box, "Xin chào các bạn", style, g)!;
    const [step] = covers(old, [seg(1000, 2000, "Xin chào các bạn")], 1500);
    expect(step!.w).toBeCloseTo(line.width * 1000, 0);
    expect(step!.w).toBeLessThan(600);
  });
});

describe("WatermarkFields rect inputs", () => {
  const anchored = { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 20 } as const;
  const base: Watermark = {
    id: "pic", kind: "image", text: null, image_artifact_id: null, rect: { x: 0.1, y: 0.1, width: 0.1, height: 0.1 }, opacity: 1, enabled: true,
  };
  const resolved = { x: 0.77, y: 0.862, width: 0.2, height: 0.108 };
  const field = (c: HTMLElement, edge: "width" | "height") => c.querySelector<HTMLInputElement>(`input[id$="-${edge}"]`)!;
  const setup = (watermark: Watermark, resolvedRect?: typeof resolved) => {
    const onChange = vi.fn();
    const view = render(<WatermarkFields watermark={watermark} resolvedRect={resolvedRect} onChange={onChange} onRemove={vi.fn()} />);
    return { ...view, onChange };
  };

  it("shows the resolved size of a placed watermark", () => {
    const { container } = setup({ ...base, placement: anchored }, resolved);
    expect(field(container, "width").value).toBe("20");
    expect(field(container, "height").value).toBe("10.8");
  });

  it("keeps the placement when the typed size is the resolved one and drops it when it differs", () => {
    const { container, onChange } = setup({ ...base, placement: anchored }, resolved);
    fireEvent.change(field(container, "width"), { target: { value: "20.0" } });
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.change(field(container, "height"), { target: { value: "5" } });
    expect(onChange).toHaveBeenCalledWith({ rect: { ...resolved, height: 0.05 }, placement: null });
  });

  it("leaves a free rect's patch as it was", () => {
    const { container, onChange } = setup(base);
    fireEvent.change(field(container, "height"), { target: { value: "5" } });
    expect(onChange).toHaveBeenCalledWith({ rect: { ...base.rect, height: 0.05 } });
  });
});
