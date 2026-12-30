export const DRIFT_THRESHOLD_MS = 80;
export const DRIFT_CHECK_INTERVAL_MS = 250;
export interface MediaLike {
  currentTime: number;
  playbackRate: number;
  paused: boolean;
  preservesPitch: boolean;
  volume: number;
  muted: boolean;
  play(): Promise<void>;
  pause(): void;
  addEventListener(type: string, cb: () => void): void;
  removeEventListener(type: string, cb: () => void): void;
}
/** Where a track that does not run in video time should be, in seconds; null: silent at this point. It keeps its own tempo. */
export type TrackClock = (masterTime: number) => number | null;
/** Added music has no lips to match, and every jump is heard: it is only moved when it is clearly off. */
export const CLOCK_DRIFT_THRESHOLD_MS = 300;

/** Added music starts with the kept part, plays at its own tempo and loops. */
export function musicClock(opts: { startS: number; endS: number; speed: number; lengthS(): number }): TrackClock {
  return (t) => {
    if (t < opts.startS || t >= opts.endS) return null;
    const played = (t - opts.startS) / opts.speed;
    const length = opts.lengthS();
    return Number.isFinite(length) && length > 0 ? played % length : played;
  };
}

export class AvSync {
  private readonly slaves = new Set<MediaLike>();
  private readonly clocks = new Map<MediaLike, TrackClock>();
  private readonly cleanups: (() => void)[] = [];
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly clear: (id: ReturnType<typeof setInterval>) => void;
  constructor(
    private readonly master: MediaLike,
    opts: {
      setInterval?: typeof setInterval;
      clearInterval?: typeof clearInterval;
    } = {},
  ) {
    const set = opts.setInterval ?? setInterval;
    // Never keep the bare global: calling it as this.clear(...) makes the AvSync instance its receiver, and
    // browsers reject that with "Illegal invocation" — which used to blank the app when leaving the editor.
    const clear = opts.clearInterval ?? clearInterval;
    this.clear = (id) => clear(id);
    this.timer = set(() => {
      if (!master.paused) this.check();
    }, DRIFT_CHECK_INTERVAL_MS);
    const on = (type: string, cb: () => void) => {
      master.addEventListener(type, cb);
      this.cleanups.push(() => master.removeEventListener(type, cb));
    };
    const syncTime = () => {
      for (const s of this.slaves) this.place(s);
    };
    const playAll = () => {
      for (const s of this.slaves) this.start(s);
    };
    on("play", () => {
      syncTime();
      playAll();
    });
    on("playing", () => {
      syncTime();
      playAll();
    });
    on("pause", () => {
      for (const s of this.slaves) s.pause();
    });
    on("seeking", () => {
      for (const s of this.slaves) s.pause();
    });
    on("seeked", () => {
      syncTime();
      if (!master.paused) playAll();
    });
    on("waiting", () => {
      for (const s of this.slaves) s.pause();
    });
    on("ratechange", () => this.setRate(master.playbackRate));
  }
  /** `clock`: for a track that does not run in video time. */
  addSlave(el: MediaLike, clock?: TrackClock): () => void {
    this.slaves.add(el);
    if (clock) this.clocks.set(el, clock);
    this.place(el);
    el.playbackRate = clock ? 1 : this.master.playbackRate;
    el.preservesPitch = true;
    if (!this.master.paused) this.start(el);
    return () => this.release(el);
  }
  /** Where the track belongs now; null: it should be silent. */
  private target(el: MediaLike): number | null {
    const clock = this.clocks.get(el);
    return clock ? clock(this.master.currentTime) : this.master.currentTime;
  }
  private place(el: MediaLike): void {
    const at = this.target(el);
    if (at !== null) el.currentTime = at;
  }
  private start(el: MediaLike): void {
    if (this.target(el) === null) el.pause();
    else void el.play().catch(() => undefined);
  }
  /** A track that is let go is stopped too: WebKit can keep it sounding after its element has left the page. */
  private release(el: MediaLike): void {
    this.slaves.delete(el);
    this.clocks.delete(el);
    el.pause();
  }
  setRate(rate: number): void {
    this.master.playbackRate = rate;
    this.master.preservesPitch = true;
    for (const s of this.slaves) {
      if (this.clocks.has(s)) continue;
      s.playbackRate = rate;
      s.preservesPitch = true;
    }
  }
  check(): void {
    for (const s of this.slaves) {
      const at = this.target(s);
      const own = this.clocks.has(s);
      if (at === null) {
        if (!s.paused) s.pause();
        continue;
      }
      if (Math.abs(s.currentTime - at) * 1000 > (own ? CLOCK_DRIFT_THRESHOLD_MS : DRIFT_THRESHOLD_MS)) s.currentTime = at;
      if (own && s.paused) this.start(s);
    }
  }
  dispose(): void {
    for (const fn of this.cleanups) fn();
    this.clear(this.timer);
    for (const s of [...this.slaves]) this.release(s);
  }
}
export function previewVolume(v: number, scale = 1): number {
  return Math.max(0, Math.min(1, v / scale));
}
/**
 * A media element cannot play louder than 100%. When a sounding track is set higher, every track is turned down by
 * this same factor, so the preview keeps the balance of the exported file.
 */
export function previewScale(gains: number[]): number {
  return Math.max(1, ...gains);
}
