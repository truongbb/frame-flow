import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ListenButton } from "@/features/editor/ListenButton";
import { useVolumePreview, VOLUME_PREVIEW_SCOPE, type PreviewTrack } from "@/features/editor/use-volume-preview";
import { LocaleProvider } from "@/i18n";
import { FakeAudio, installFakeAudio } from "../../support/fake-audio";

let restore: () => void;
beforeEach(() => { restore = installFakeAudio(); });
afterEach(() => restore());

const voice = (gain: number): PreviewTrack => ({ key: "voice", url: "blob:voice", gain, timeline: true });
const original = (gain: number): PreviewTrack => ({ key: "original", url: "blob:video", gain, timeline: true });

function Harness({ tracks, startS = () => 12.5, onStart }: { tracks: PreviewTrack[]; startS?: () => number; onStart?: () => void }) {
  const preview = useVolumePreview(tracks, { startS, onStart });
  return <div>
    <div {...VOLUME_PREVIEW_SCOPE}><button type="button" aria-label="slider">slider</button></div>
    <ListenButton preview={preview} help="help" />
    <button type="button">Save</button>
    <input aria-label="field" />
  </div>;
}
const view = (ui: ReactElement) => render(<LocaleProvider initialLocale="en">{ui}</LocaleProvider>);
const listen = () => screen.getByRole("button", { name: "Listen with these volumes" });
const sounding = () => FakeAudio.all.filter((a) => a.sounding);

describe("volume preview", () => {
  it("plays every track together from the playhead, each at the level of its slider", async () => {
    const onStart = vi.fn();
    view(<Harness tracks={[original(0.6), voice(1.2)]} onStart={onStart} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    expect(onStart).toHaveBeenCalledTimes(1);
    const [video, track] = FakeAudio.all;
    expect(video.src).toBe("blob:video");
    expect(track.src).toBe("blob:voice");
    // A media element tops out at 100%: everything is scaled by the loudest (1.2) and keeps the render's balance.
    expect(track.volume).toBeCloseTo(1);
    expect(video.volume).toBeCloseTo(0.5);
    expect(video.currentTime).toBe(12.5);
    expect(track.currentTime).toBe(12.5);
    expect(screen.getByRole("button", { name: "Stop listening" })).toHaveAttribute("aria-pressed", "true");
  });

  it("plays levels up to 100% as they are", async () => {
    view(<Harness tracks={[original(0.3), voice(0.8)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    expect(FakeAudio.all.map((a) => a.volume)).toEqual([0.3, 0.8]);
  });

  it("moves the level while it plays when a slider moves", async () => {
    const { rerender } = view(<Harness tracks={[original(0.6), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    rerender(<LocaleProvider initialLocale="en"><Harness tracks={[original(0.6), voice(0.4)]} /></LocaleProvider>);
    expect(FakeAudio.all.map((a) => a.volume)).toEqual([0.6, 0.4]);
    rerender(<LocaleProvider initialLocale="en"><Harness tracks={[original(0.6), voice(2)]} /></LocaleProvider>);
    expect(FakeAudio.all[1].volume).toBe(1);
    expect(FakeAudio.all[0].volume).toBeCloseTo(0.3);
    // Still the same two sounds, still playing.
    expect(sounding()).toHaveLength(2);
    expect(FakeAudio.all).toHaveLength(2);
  });

  it("repeats a short sample and starts it from its beginning", async () => {
    view(<Harness tracks={[original(1), { key: "voice", url: "blob:sample", gain: 1, loop: true }]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    const sample = FakeAudio.all[1];
    expect(sample.loop).toBe(true);
    expect(sample.currentTime).toBe(0);
    // The sample never ends on its own: the video's sound ending ends the listening.
    act(() => FakeAudio.all[0].finish());
    expect(sounding()).toHaveLength(0);
  });

  it("toggles: the same button stops it, and nothing is left holding a source", async () => {
    view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Stop listening" }));
    expect(sounding()).toHaveLength(0);
    for (const a of FakeAudio.all) { expect(a.pause).toHaveBeenCalled(); expect(a.src).toBe(""); expect(a.load).toHaveBeenCalled(); }
    expect(screen.getByRole("button", { name: "Listen with these volumes" })).toHaveAttribute("aria-pressed", "false");
  });

  it("stops itself when the sounds that do not repeat have ended", async () => {
    view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    act(() => FakeAudio.all[0].finish());
    // The voice is still going.
    expect(sounding()).toHaveLength(1);
    act(() => FakeAudio.all[1].finish());
    expect(sounding()).toHaveLength(0);
    expect(listen()).toBeInTheDocument();
  });

  const stoppers: [string, () => void][] = [
    ["a press on Save", () => fireEvent.pointerDown(screen.getByRole("button", { name: "Save" }))],
    ["a click on Save", () => fireEvent.click(screen.getByRole("button", { name: "Save" }))],
    ["a key typed elsewhere", () => fireEvent.keyDown(screen.getByLabelText("field"), { key: "a" })],
    ["a press on the page", () => fireEvent.pointerDown(document.body)],
    ["the window losing focus", () => fireEvent.blur(window)],
    ["the page being hidden", () => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      fireEvent(document, new Event("visibilitychange"));
      Reflect.deleteProperty(document, "hidden");
    }],
    ["history navigation", () => fireEvent(window, new PopStateEvent("popstate"))],
  ];
  it.each(stoppers)("stops on %s", async (_name, act_) => {
    view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    act(act_);
    expect(sounding()).toHaveLength(0);
    for (const a of FakeAudio.all) expect(a.src).toBe("");
    expect(screen.getByRole("button", { name: "Listen with these volumes" })).toBeInTheDocument();
  });

  it("keeps playing on a press inside the sliders", async () => {
    view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    fireEvent.pointerDown(screen.getByRole("button", { name: "slider" }));
    fireEvent.click(screen.getByRole("button", { name: "slider" }));
    fireEvent.keyDown(screen.getByRole("button", { name: "slider" }), { key: "ArrowRight" });
    expect(sounding()).toHaveLength(2);
  });

  it("stops when the screen goes away", async () => {
    const { unmount } = view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    unmount();
    expect(sounding()).toHaveLength(0);
    for (const a of FakeAudio.all) { expect(a.pause).toHaveBeenCalled(); expect(a.src).toBe(""); }
  });

  it("stops when the sounds change (another mode or a new voice track)", async () => {
    const { rerender } = view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(2));
    rerender(<LocaleProvider initialLocale="en"><Harness tracks={[original(1), { ...voice(1), url: "blob:other" }]} /></LocaleProvider>);
    expect(sounding()).toHaveLength(0);
  });

  it("starts over from the beginning on a second start, with no sound left from the first", async () => {
    view(<Harness tracks={[original(1)]} />);
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Stop listening" }));
    fireEvent.click(listen());
    await waitFor(() => expect(sounding()).toHaveLength(1));
    expect(FakeAudio.all).toHaveLength(2);
    expect(FakeAudio.all[0].sounding).toBe(false);
  });

  it("says so when no sound can be played, and leaves nothing behind", async () => {
    FakeAudio.playResult = () => Promise.reject(new Error("not allowed"));
    view(<Harness tracks={[original(1), voice(1)]} />);
    fireEvent.click(listen());
    expect(await screen.findByRole("alert")).toHaveTextContent("The sound could not be played.");
    expect(sounding()).toHaveLength(0);
    for (const a of FakeAudio.all) expect(a.src).toBe("");
  });

  it("has nothing to play without sounds: the button is off", () => {
    view(<Harness tracks={[]} />);
    expect(listen()).toBeDisabled();
  });
});
