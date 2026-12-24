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
export class AvSync {
  private readonly slaves = new Set<MediaLike>();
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
      for (const s of this.slaves) s.currentTime = master.currentTime;
    };
    on("play", () => {
      syncTime();
      for (const s of this.slaves) void s.play().catch(() => undefined);
    });
    on("playing", () => {
      syncTime();
      for (const s of this.slaves) void s.play().catch(() => undefined);
    });
    on("pause", () => {
      for (const s of this.slaves) s.pause();
    });
    on("seeking", () => {
      for (const s of this.slaves) s.pause();
    });
    on("seeked", () => {
      syncTime();
      if (!master.paused)
        for (const s of this.slaves) void s.play().catch(() => undefined);
    });
    on("waiting", () => {
      for (const s of this.slaves) s.pause();
    });
    on("ratechange", () => this.setRate(master.playbackRate));
  }
  addSlave(el: MediaLike): () => void {
    this.slaves.add(el);
    el.currentTime = this.master.currentTime;
    el.playbackRate = this.master.playbackRate;
    el.preservesPitch = true;
    if (!this.master.paused) void el.play().catch(() => undefined);
    return () => this.release(el);
  }
  /** A track that is let go is stopped too: WebKit can keep it sounding after its element has left the page. */
  private release(el: MediaLike): void {
    this.slaves.delete(el);
    el.pause();
  }
  setRate(rate: number): void {
    this.master.playbackRate = rate;
    this.master.preservesPitch = true;
    for (const s of this.slaves) {
      s.playbackRate = rate;
      s.preservesPitch = true;
    }
  }
  check(): void {
    for (const s of this.slaves)
      if (
        Math.abs(s.currentTime - this.master.currentTime) * 1000 >
        DRIFT_THRESHOLD_MS
      )
        s.currentTime = this.master.currentTime;
  }
  dispose(): void {
    for (const fn of this.cleanups) fn();
    this.clear(this.timer);
    for (const s of [...this.slaves]) this.release(s);
  }
}
export function previewVolume(v: number): number {
  return Math.max(0, Math.min(1, v));
}
