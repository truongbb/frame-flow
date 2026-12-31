import { vi } from "vitest";

/** A stand-in for `new Audio()`: jsdom plays nothing, so a test reads what the app asked of each element. */
export class FakeAudio extends EventTarget {
  static all: FakeAudio[] = [];
  /** What play() settles to; set to reject to simulate a blocked or unsupported sound. */
  static playResult: () => Promise<void> = () => Promise.resolve();
  src = "";
  volume = 1;
  loop = false;
  preload = "";
  currentTime = 0;
  paused = true;
  ended = false;
  play = vi.fn(() => { this.paused = false; return FakeAudio.playResult(); });
  pause = vi.fn(() => { this.paused = true; });
  load = vi.fn();
  constructor() {
    super();
    FakeAudio.all.push(this);
  }
  removeAttribute(name: string) { if (name === "src") this.src = ""; }
  /** The sound reached its end. */
  finish() { this.ended = true; this.paused = true; this.dispatchEvent(new Event("ended")); }
  /** Sounding now: not paused and still holding a source. */
  get sounding() { return !this.paused && this.src !== ""; }
}

/** Replaces the global Audio constructor for a test; call the returned function to restore it. */
export function installFakeAudio(): () => void {
  FakeAudio.all = [];
  FakeAudio.playResult = () => Promise.resolve();
  const original = globalThis.Audio;
  globalThis.Audio = FakeAudio as unknown as typeof Audio;
  return () => { globalThis.Audio = original; };
}
