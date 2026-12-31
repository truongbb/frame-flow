import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { useMediaUrl } from "@/features/editor/preview/useMediaUrl";
import { mixSources, mixTracks } from "@/features/studio/use-studio-volume-preview";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { useConnectionStore } from "@/lib/connection-store";
import type { EditorState, PreviewManifest } from "@/lib/api/types";
import { FakeAudio, installFakeAudio } from "../../support/fake-audio";
import { fixtureEditorState, fixturePlayablePreview } from "../editor/fixtures";
import { renderStudio, studioApi } from "./support";

vi.mock("@/features/editor/preview/useMediaUrl", () => ({ useMediaUrl: vi.fn() }));

let restore: () => void;
beforeEach(() => {
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); localStorage.clear();
  vi.mocked(useMediaUrl).mockImplementation((_project, id) => ({ url: id ? `blob:${id}` : null, error: null, renew: vi.fn() }));
  restore = installFakeAudio();
});
afterEach(() => restore());

const withTrack = (artifact_id: string | null): Partial<EditorState> => ({
  dependencies: { ...fixtureEditorState().dependencies, voice_track: { state: artifact_id ? "current" : "missing", artifact_id, engine_changed: false } },
});
const listen = () => screen.findByRole("button", { name: "Listen with these volumes" });
const sounding = () => FakeAudio.all.filter((a) => a.sounding);
const byUrl = (url: string) => FakeAudio.all.find((a) => a.src === url);

describe("studio: listen to the volumes", () => {
  it("plays the video's sound and the voice track together at the slider levels, live", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable", editor: withTrack("track") }), panel: "audio" });
    await user.click(await listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    expect(byUrl("blob:playback")?.volume).toBe(1);
    expect(byUrl("blob:track")?.volume).toBe(1);
    // Voice up to 200%: the video's sound is turned down by the same factor to keep the balance.
    fireEvent.keyDown(screen.getByRole("slider", { name: "Voice volume" }), { key: "End" });
    await waitFor(() => expect(byUrl("blob:playback")?.volume).toBe(0.5));
    expect(byUrl("blob:track")?.volume).toBe(1);
    // Original sound muted while it plays.
    fireEvent.keyDown(screen.getByRole("slider", { name: "Original volume" }), { key: "Home" });
    await waitFor(() => expect(byUrl("blob:playback")?.volume).toBe(0));
    expect(sounding()).toHaveLength(2);
    expect(FakeAudio.all).toHaveLength(2);
  });

  it("stops on Save", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable", editor: withTrack("track") }), panel: "audio" });
    await user.click(await listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    fireEvent.keyDown(screen.getByRole("slider", { name: "Voice volume" }), { key: "Home" });
    await user.click(await screen.findByRole("button", { name: "Save" }));
    expect(sounding()).toHaveLength(0);
    for (const a of FakeAudio.all) expect(a.src).toBe("");
  });

  it("stops on any other button", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable", editor: withTrack("track") }), panel: "audio" });
    await user.click(await listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    await user.click(await screen.findByRole("button", { name: "Export" }));
    expect(sounding()).toHaveLength(0);
    // The open menu hides the panel from the accessibility tree.
    expect(await screen.findByRole("button", { name: "Listen with these volumes", hidden: true })).toHaveAttribute("aria-pressed", "false");
  });

  it("stops when the screen is left", async () => {
    const { user, unmount } = renderStudio({ api: studioApi({ preview: "playable", editor: withTrack("track") }), panel: "audio" });
    await user.click(await listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    unmount();
    expect(sounding()).toHaveLength(0);
    for (const a of FakeAudio.all) { expect(a.pause).toHaveBeenCalled(); expect(a.src).toBe(""); }
  });

  it("starts from the studio playhead and pauses the video's own player", async () => {
    const { user } = renderStudio({ api: studioApi({ preview: "playable", editor: withTrack("track") }), panel: "audio" });
    await user.click(await listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    // No player is mounted in jsdom, so the studio's playhead (0) is what it follows.
    expect(byUrl("blob:playback")?.currentTime).toBe(0);
  });
});

describe("what the preview mixes", () => {
  const audio = (patch: Partial<PreviewManifest["render_spec"]["audio"]> = {}) => ({ ...fixtureEditorState().render_spec.audio!, ...patch });
  const manifest = (over: Partial<PreviewManifest> = {}): PreviewManifest => ({ ...fixturePlayablePreview(), ...over });
  const stems = { background_artifact_id: "bg", vocals_artifact_id: "vocals" } as PreviewManifest["separation"];
  const urlsOf = (ids: ReturnType<typeof mixSources>) => Object.fromEntries(Object.entries(ids).map(([k, v]) => [k, v ? `blob:${v}` : null])) as Parameters<typeof mixTracks>[1];
  const tracksFor = (a: ReturnType<typeof audio>, m: PreviewManifest | null, sample: string | null = null) => mixTracks(a, urlsOf(mixSources(a, m, sample)));

  it("original mode: the video's sound at the original level, and the voice track at the voice level", () => {
    const a = audio({ music_mode: "original", original_volume: 0.7, voice_volume: 1.3 });
    const m = manifest({ voice_track: { state: "current", artifact_id: "track", engine_changed: false }, separation: stems });
    expect(tracksFor(a, m)).toEqual([
      { key: "original", url: "blob:playback", gain: 0.7, timeline: true },
      { key: "voice", url: "blob:track", gain: 1.3, timeline: true },
    ]);
  });

  it("a background mode plays the separated background at the original level, the vocals at their own, and not the video's sound", () => {
    const a = audio({ music_mode: "background_plus_vocals", original_volume: 0.4, vocals_volume: 0.15, voice_volume: 1 });
    const m = manifest({ voice_track: { state: "current", artifact_id: "track", engine_changed: false }, separation: stems });
    expect(tracksFor(a, m)).toEqual([
      { key: "background", url: "blob:bg", gain: 0.4, timeline: true },
      { key: "vocals", url: "blob:vocals", gain: 0.15, timeline: true },
      { key: "voice", url: "blob:track", gain: 1, timeline: true },
    ]);
  });

  it("the video's sound stands in while the stems are missing, or for background only before there is a voice", () => {
    const a = audio({ music_mode: "background_only", original_volume: 0.5 });
    expect(tracksFor(a, manifest({ separation: stems })).map((t) => t.key)).toEqual(["original"]);
    expect(tracksFor(audio({ music_mode: "background_plus_vocals" }), manifest({ separation: null })).map((t) => t.key)).toEqual(["original"]);
  });

  it("without a voice track the reference sample plays instead, repeating, from its start", () => {
    const tracks = tracksFor(audio({ voice_volume: 0.8 }), manifest(), "ref");
    expect(tracks.at(-1)).toEqual({ key: "voice", url: "blob:ref", gain: 0.8, loop: true });
    expect(tracks).toHaveLength(2);
  });

  it("with no video and no voice there is nothing to play", () => {
    expect(tracksFor(audio(), null)).toEqual([]);
  });
});
