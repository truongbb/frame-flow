import { afterEach, describe, expect, it, vi } from "vitest";
import {
  AvSync,
  musicClock,
  previewScale,
  previewVolume,
  type MediaLike,
} from "@/features/editor/preview/sync";

class FakeMedia implements MediaLike {
  currentTime = 0;
  playbackRate = 1;
  paused = true;
  preservesPitch = false;
  volume = 1;
  muted = false;
  listeners = new Map<string, Set<() => void>>();
  play = vi.fn(async () => {
    this.paused = false;
  });
  pause = vi.fn(() => {
    this.paused = true;
  });
  addEventListener(type: string, cb: () => void) {
    const set = this.listeners.get(type) ?? new Set();
    set.add(cb);
    this.listeners.set(type, set);
  }
  removeEventListener(type: string, cb: () => void) {
    this.listeners.get(type)?.delete(cb);
  }
  dispatch(type: string) {
    this.listeners.get(type)?.forEach((cb) => cb());
  }
}
afterEach(() => vi.useRealTimers());
describe("AvSync", () => {
  it("starts a late audio track at the playing video's current position", async () => {
    vi.useFakeTimers();
    const video = new FakeMedia();
    video.currentTime = 12.5;
    video.playbackRate = 1.5;
    video.paused = false;
    const audio = new FakeMedia();
    const sync = new AvSync(video);
    sync.addSlave(audio);
    await Promise.resolve();
    expect(audio.currentTime).toBe(12.5);
    expect(audio.playbackRate).toBe(1.5);
    expect(audio.paused).toBe(false);
    sync.dispose();
  });
  it("stops a playing track when it is taken away, and every track on dispose", () => {
    vi.useFakeTimers();
    const video = new FakeMedia();
    video.paused = false;
    const voice = new FakeMedia(), background = new FakeMedia();
    const sync = new AvSync(video);
    const remove = sync.addSlave(voice);
    sync.addSlave(background);
    expect([voice.paused, background.paused]).toEqual([false, false]);
    remove();
    expect([voice.paused, background.paused]).toEqual([true, false]);
    sync.dispose();
    expect(background.paused).toBe(true);
    // The video itself is not this class's to stop.
    expect(video.paused).toBe(false);
  });
  it("resyncs voice after ratechange, buffering and seek; threshold is 80 ms", () => {
    vi.useFakeTimers();
    const v = new FakeMedia(),
      a = new FakeMedia(),
      s = new AvSync(v);
    s.addSlave(a);
    v.currentTime = 10;
    v.paused = false;
    v.dispatch("play");
    expect(a.currentTime).toBe(10);
    expect(a.play).toHaveBeenCalledOnce();
    s.setRate(1.5);
    expect([v.playbackRate, a.playbackRate, a.preservesPitch]).toEqual([
      1.5,
      1.5,
      true,
    ]);
    v.playbackRate = 0.75;
    v.dispatch("ratechange");
    expect(a.playbackRate).toBe(0.75);
    v.dispatch("waiting");
    expect(a.pause).toHaveBeenCalledOnce();
    v.currentTime = 12;
    v.dispatch("playing");
    expect(a.currentTime).toBe(12);
    v.currentTime = 30;
    v.dispatch("seeking");
    v.dispatch("seeked");
    expect(a.currentTime).toBe(30);
    a.currentTime = 30.079;
    s.check();
    expect(a.currentTime).toBe(30.079);
    a.currentTime = 30.081;
    s.check();
    expect(a.currentTime).toBe(30);
    a.currentTime = 30.08;
    s.check();
    expect(a.currentTime).toBe(30.08);
    s.dispose();
  });
  it("runs checks while playing and removes listeners, slave and timer on dispose", () => {
    vi.useFakeTimers();
    const v = new FakeMedia(),
      a = new FakeMedia(),
      s = new AvSync(v);
    const remove = s.addSlave(a);
    v.paused = false;
    v.dispatch("play");
    v.currentTime = 5;
    vi.advanceTimersByTime(250);
    expect(a.currentTime).toBe(5);
    remove();
    v.currentTime = 7;
    v.dispatch("playing");
    expect(a.currentTime).toBe(5);
    s.dispose();
    expect(vi.getTimerCount()).toBe(0);
    expect([...v.listeners.values()].every((set) => set.size === 0)).toBe(true);
  });
  it("keeps slaves paused after a paused seek and tolerates rejected play", async () => {
    vi.useFakeTimers();
    const v = new FakeMedia(),
      a = new FakeMedia(),
      s = new AvSync(v);
    a.play.mockRejectedValue(new Error("autoplay blocked"));
    s.addSlave(a);
    v.currentTime = 2;
    v.dispatch("seeked");
    expect(a.currentTime).toBe(2);
    expect(a.play).not.toHaveBeenCalled();
    v.paused = false;
    v.dispatch("playing");
    await Promise.resolve();
    s.dispose();
  });
  it("scales every level by the loudest one above 100%", () => {
    const scale = previewScale([2, 0.5, 1]);
    expect([2, 0.5, 1].map((v) => previewVolume(v, scale))).toEqual([1, 0.25, 0.5]);
    expect(previewScale([0.3, 1])).toBe(1);
  });
  it("caps volume and floors at zero", () => {
    expect([previewVolume(1.6), previewVolume(-1), previewVolume(0.4)]).toEqual(
      [1, 0, 0.4],
    );
  });
});

describe("added music", () => {
  const clock = musicClock({ startS: 2, endS: 12, speed: 2, lengthS: () => 3 });
  it("starts with the kept part, runs in output time and loops", () => {
    expect([1.9, 2, 4, 8, 11, 12].map(clock)).toEqual([null, 0, 1, 0, 1.5, null]);
    // Until its length is known it is only placed, not looped.
    expect(musicClock({ startS: 0, endS: Infinity, speed: 1, lengthS: () => NaN })(7)).toBe(7);
  });
  it("keeps its own tempo, ignores small drift and is silent outside the kept part", async () => {
    vi.useFakeTimers();
    const video = new FakeMedia(), music = new FakeMedia(), voice = new FakeMedia();
    video.currentTime = 4;
    video.playbackRate = 2;
    const sync = new AvSync(video);
    sync.addSlave(music, clock);
    sync.addSlave(voice);
    expect([music.playbackRate, voice.playbackRate, music.currentTime]).toEqual([1, 2, 1]);
    video.paused = false;
    video.dispatch("play");
    expect(music.paused).toBe(false);
    music.currentTime = 1.2;
    sync.check();
    expect(music.currentTime).toBe(1.2);
    music.currentTime = 2;
    sync.check();
    expect(music.currentTime).toBe(1);
    sync.setRate(1.5);
    expect([music.playbackRate, voice.playbackRate]).toEqual([1, 1.5]);
    video.currentTime = 12.5;
    sync.check();
    expect([music.paused, voice.paused]).toEqual([true, false]);
    video.currentTime = 3;
    sync.check();
    expect(music.paused).toBe(false);
    sync.dispose();
    expect(music.paused).toBe(true);
  });
});
