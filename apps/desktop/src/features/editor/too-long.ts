import { patchSegment, setLocalization, type EditorDraft } from "./model";

/** The engine's hard limit for `fitting.max_speed`. */
export const SPEED_LIMIT = 1.5;
/** The engine keeps this much silence between one line's voice and the next line. */
const GUARD_MS = 150;

type Line = EditorDraft["segments"][number];
export interface TooLongLine {
  segment: Line;
  /** The voice at its natural speed, and the time it has: up to the next line when it may use the gap after it. */
  voiceMs: number;
  availableMs: number;
  /** The start that makes it fit at the current top speed by using the silence before it, if there is enough. */
  earlierStartMs: number | null;
  /** The top speed it needs as timed now; above SPEED_LIMIT it cannot fit by speed alone. */
  neededSpeed: number;
}

/** Lines whose voice was made but does not fit, leaving out those the draft's own changes already make room for. */
export function tooLongLines(d: EditorDraft): TooLongLine[] {
  const fitting = d.localization_settings?.fitting;
  const madeAt = d.base.localization_settings?.fitting.max_speed;
  if (!fitting || !madeAt) return [];
  return d.segments.flatMap((segment, i) => {
    const { committed } = segment;
    const duration = committed?.voice.duration_ms;
    if (committed?.voice.state !== "failed" || !duration || !segment.voice_enabled || segment.translated_text !== committed.translated_text) return [];
    const next = d.segments[i + 1], previous = d.segments[i - 1];
    // The engine reports how long the voice is after speeding it up as far as it was allowed to.
    const voiceMs = duration * madeAt;
    const limit = next ? next.start_ms - GUARD_MS : d.base.duration_ms ?? segment.end_ms;
    const end = fitting.allow_gap_borrow ? Math.max(segment.end_ms, limit) : segment.end_ms;
    const availableMs = end - segment.start_ms;
    const fitsAt = (speed: number) => voiceMs <= availableMs * speed + 1e-6;
    if (fitsAt(fitting.max_speed)) return [];
    // Rounded up to a step the settings use, with a little to spare for the duration's own rounding.
    const stepped = Math.ceil((voiceMs / availableMs + 0.002) * 20) / 20;
    const neededSpeed = fitsAt(SPEED_LIMIT) ? Math.min(SPEED_LIMIT, stepped) : stepped;
    const start = Math.floor((end - voiceMs / fitting.max_speed - 10) / 50) * 50;
    // The previous voice may itself reach past the end of its line.
    const free = previous ? Math.max(previous.end_ms, previous.start_ms + (previous.committed?.voice.duration_ms ?? 0)) + GUARD_MS : 0;
    return [{ segment, voiceMs, availableMs, neededSpeed, earlierStartMs: start >= free ? start : null }];
  });
}

/** Starts every line that has enough silence before it early enough for its voice to fit. */
export function startEarlier(d: EditorDraft): EditorDraft {
  return tooLongLines(d).reduce((next, line) => line.earlierStartMs === null ? next : patchSegment(next, line.segment.id, { start_ms: line.earlierStartMs }), d);
}

/** The top speed that makes every line fit that speed alone can fit; null when it helps none. */
export function speedThatFits(lines: TooLongLine[]): number | null {
  const speeds = lines.map((line) => line.neededSpeed).filter((speed) => speed <= SPEED_LIMIT);
  return speeds.length ? Math.max(...speeds) : null;
}

export function speakFaster(d: EditorDraft): EditorDraft {
  const speed = speedThatFits(tooLongLines(d));
  const settings = d.localization_settings;
  return speed === null || !settings ? d : setLocalization(d, { ...settings, fitting: { ...settings.fitting, max_speed: speed } });
}
