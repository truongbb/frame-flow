import { describe, expect, it } from "vitest";
import { draftFromState, patchSegment } from "@/features/editor/model";
import { speakFaster, speedThatFits, startEarlier, tooLongLines } from "@/features/editor/too-long";
import { fixtureEditorState, fixtureSegment } from "./fixtures";

/** Three lines; the middle one's voice was refused at 1.2×, `durationMs` long at that speed. */
function draft(o: { before?: number; after?: number; durationMs?: number; previousVoiceMs?: number } = {}) {
  const { before = 1000, after = 0, durationMs = 2867, previousVoiceMs = 1500 } = o;
  const voice = (state: "ready" | "failed", duration_ms: number) => ({ state, voice_artifact_id: "v", artifact_id: "a", duration_ms });
  const segments = [
    { ...fixtureSegment("a", 0, 10_000 - before - 1500, 10_000 - before, "甲", "một"), voice: voice("ready", previousVoiceMs) },
    { ...fixtureSegment("b", 1, 10_000, 12_500, "乙", "hai"), voice: voice("failed", durationMs) },
    { ...fixtureSegment("c", 2, 12_500 + after, 16_000, "丙", "ba"), voice: voice("ready", 3000) },
  ];
  return draftFromState(fixtureEditorState({ segments, duration_ms: 20_000 }));
}

describe("lines whose voice is too long", () => {
  it("offers the silence before the line, or a faster voice", () => {
    const [line, ...rest] = tooLongLines(draft());
    expect(rest).toEqual([]);
    expect(line.segment.id).toBe("b");
    expect(line.availableMs).toBe(2500);
    expect(Math.round(line.voiceMs)).toBe(3440);
    expect(line.neededSpeed).toBe(1.4);
    // 3440 ms at 1.2× needs 2867 ms: it must start by 9633.
    expect(line.earlierStartMs).toBe(9600);
  });

  it("no longer counts a line the draft makes room for", () => {
    const earlier = startEarlier(draft());
    expect(earlier.segments[1].start_ms).toBe(9600);
    expect(tooLongLines(earlier)).toEqual([]);
    const faster = speakFaster(draft());
    expect(faster.localization_settings?.fitting.max_speed).toBe(1.4);
    expect(faster.localization_dirty).toBe(true);
    expect(tooLongLines(faster)).toEqual([]);
    // Another text needs another voice, whose length is not known yet.
    expect(tooLongLines(patchSegment(draft(), "b", { translated_text: "ngắn" }))).toEqual([]);
    expect(tooLongLines(patchSegment(draft(), "b", { voice_enabled: false }))).toEqual([]);
  });

  it("does not start a line over the one before it, nor over a voice that runs past its own line", () => {
    expect(tooLongLines(draft({ before: 400 }))[0].earlierStartMs).toBeNull();
    expect(tooLongLines(draft({ previousVoiceMs: 2100 }))[0].earlierStartMs).toBeNull();
    expect(startEarlier(draft({ before: 400 })).segments[1].start_ms).toBe(10_000);
  });

  it("offers the highest speed to a voice that needs exactly that", () => {
    const exact = draft({ before: 0, durationMs: 3125 });   // 3750 ms in 2500 ms
    expect(tooLongLines(exact)[0].neededSpeed).toBe(1.5);
    expect(tooLongLines(speakFaster(exact))).toEqual([]);
    // One millisecond more, and no allowed speed is enough.
    expect(speedThatFits(tooLongLines(draft({ before: 0, durationMs: 3126 })))).toBeNull();
  });

  it("does not promise a speed the engine refuses", () => {
    const lines = tooLongLines(draft({ before: 0, durationMs: 4000 }));
    expect(lines[0].neededSpeed).toBeGreaterThan(1.5);
    expect(speedThatFits(lines)).toBeNull();
    expect(speakFaster(draft({ before: 0, durationMs: 4000 })).localization_dirty).toBe(false);
  });
});
