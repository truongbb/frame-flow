import { describe, expect, it } from "vitest";
import {
  DraftError,
  completeRenderSpec,
  createSegment,
  deleteSegment,
  draftFromState,
  insertLineBreak,
  isDirty,
  libraryIdOf,
  missingLibraryCopies,
  pruneLibraryStyleFields,
  swapWatermarkArtifacts,
  mergeSegments,
  migrateDraft,
  trimWindow,
  patchSegment,
  proposeSplitText,
  rebaseDraft,
  remapId,
  removeMask,
  serializeDraft,
  setLocalization,
  splitSegment,
  stageMasks,
  toSaveRequest,
  updateAudio,
  updateSubtitleStyle,
  updateTransform,
  upsertMask,
  validateDraft,
  withServerReference,
} from "@/features/editor/model";
import { createHistory, record, redo, undo } from "@/features/editor/history";
import type { Watermark } from "@/lib/api/types";
import { fixtureEditorState } from "./fixtures";

const state = fixtureEditorState(); // 3 segments a(0-1000) b(1000-2000) c(2500-3500), editor_revision 4
const p = { source_text: "x", translated_text: null };
const MASK = {
  id: "00000000-0000-4000-8000-000000000001",
  rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.2 },
  mode: "solid" as const,
  fill_rgba: "#000000FF",
  blur_radius: null,
  enabled: true,
};

it("round-trips through serialize/migrate", () => {
  const d = patchSegment(draftFromState(state), "a", { translated_text: "x" });
  expect(migrateDraft(JSON.parse(serializeDraft(d)))).toEqual(d);
});
it("rejects unknown schema versions", () => {
  expect(
    migrateDraft({
      ...JSON.parse(serializeDraft(draftFromState(state))),
      schema_version: 2,
    }),
  ).toBeNull();
  expect(migrateDraft({ foo: 1 })).toBeNull();
  expect(migrateDraft(null)).toBeNull();
  expect(
    migrateDraft({
      ...JSON.parse(serializeDraft(draftFromState(state))),
      commands: "x",
    }),
  ).toBeNull();
});
it("updates immutably and shares unchanged branches", () => {
  const d0 = draftFromState(state);
  const d1 = updateTransform(d0, { mirror: true });
  expect(d0.render_spec.transform.mirror).toBe(false);
  expect(d1.render_spec.transform.mirror).toBe(true);
  expect(d1.render_spec.subtitle_style).toBe(d0.render_spec.subtitle_style);
  expect(d1.segments).toBe(d0.segments);
  expect(state.render_spec.transform?.mirror).toBe(false);
});
it("returns the same draft for a no-op update", () => {
  const d0 = draftFromState(state);
  expect(updateTransform(d0, { mirror: false })).toBe(d0);
  expect(patchSegment(d0, "a", { translated_text: "một" })).toBe(d0);
});
it("coalesces same-field typing but preserves a later timing command", () => {
  let d = draftFromState(state);
  d = patchSegment(d, "a", { translated_text: "x" });
  d = patchSegment(d, "a", { translated_text: "xy" });
  d = patchSegment(d, "a", { end_ms: 900 });
  expect(d.commands).toEqual([
    { op: "patch", id: "a", translated_text: "xy" },
    { op: "patch", id: "a", end_ms: 900 },
  ]);
});
it("never coalesces across semantic classes or review commands", () => {
  let d = draftFromState(state);
  d = patchSegment(d, "a", { translated_text: "x" });
  d = patchSegment(d, "a", { source_text: "改" });
  expect(d.commands).toHaveLength(2);
  expect(d.segments[0].translation_status).toBe("stale"); // translation edit -> source edit stays stale
  d = patchSegment(d, "b", { review_status: "approved" });
  d = patchSegment(d, "b", { review_status: "needs_review" });
  expect(d.commands).toHaveLength(4);
});
it("predicts server statuses", () => {
  let d = draftFromState(state);
  d = patchSegment(d, "a", { translated_text: "x" });
  expect([
    d.segments[0].translation_status,
    d.segments[0].review_status,
  ]).toEqual(["complete", "edited"]);
  d = patchSegment(d, "b", { translated_text: null });
  expect(d.segments[1].translation_status).toBe("pending");
  d = patchSegment(d, "c", { review_status: "approved" });
  d = patchSegment(d, "c", { translated_text: "khác" }); // approval -> text edit is no longer approved
  expect(d.segments[2].review_status).toBe("edited");
  d = patchSegment(d, "c", { source_text: "改", translated_text: "y" });
  expect(d.segments[2].translation_status).toBe("complete");
});
it("emits split with explicit text partitions and two draft ids", () => {
  const { draft, leftId, rightId } = splitSegment(
    draftFromState(state),
    "a",
    400,
    { source_text: "前", translated_text: "t" },
    { source_text: "后", translated_text: null },
  );
  expect(draft.commands.at(-1)).toEqual({
    op: "split",
    id: "a",
    at_ms: 400,
    left: { draft_id: leftId, source_text: "前", translated_text: "t" },
    right: { draft_id: rightId, source_text: "后", translated_text: null },
  });
  expect(draft.segments.map((s) => s.id)).toEqual([leftId, rightId, "b", "c"]);
  expect(draft.segments.slice(0, 2).map((s) => s.translation_status)).toEqual([
    "complete",
    "pending",
  ]);
  expect(leftId).toMatch(/^draft:\d+$/);
  expect(leftId).not.toBe(rightId);
});
it("refuses a split outside the interval and a non-adjacent merge", () => {
  expect(() => splitSegment(draftFromState(state), "a", 1000, p, p)).toThrow(
    DraftError,
  );
  expect(() => splitSegment(draftFromState(state), "a", 0, p, p)).toThrow(
    /at_ms/,
  );
  expect(() => mergeSegments(draftFromState(state), ["a", "c"])).toThrow(/ids/);
  expect(() => mergeSegments(draftFromState(state), ["b", "a"])).toThrow(/ids/);
  expect(() => mergeSegments(draftFromState(state), ["a"])).toThrow(/ids/);
  expect(() => deleteSegment(draftFromState(state), "zzz")).toThrow(DraftError);
});
it("merges adjacent segments joining texts", () => {
  const { draft, id } = mergeSegments(draftFromState(state), ["a", "b"]);
  const m = draft.segments.find((s) => s.id === id)!;
  expect([m.start_ms, m.end_ms, m.source_text, m.translated_text]).toEqual([
    0,
    2000,
    "甲乙",
    "một hai",
  ]);
  expect(draft.commands.at(-1)).toEqual({
    op: "merge",
    ids: ["a", "b"],
    draft_id: id,
    source_text: "甲乙",
    translated_text: "một hai",
  });
  const allNull = mergeSegments(
    patchSegment(
      patchSegment(draftFromState(state), "a", { translated_text: null }),
      "b",
      { translated_text: null },
    ),
    ["a", "b"],
  );
  expect(allNull.draft.segments[0].translated_text).toBeNull();
});
it("merges repeated captions keeping one reading and the entire display interval", () => {
  const d = patchSegment(draftFromState(state), "b", { source_text: "甲", translated_text: "một" });
  const { draft, id } = mergeSegments(d, ["a", "b"]);
  const segment = draft.segments.find((s) => s.id === id)!;
  expect([segment.start_ms, segment.end_ms, segment.source_text, segment.translated_text]).toEqual([0, 2000, "甲", "một"]);
  expect(draft.commands.at(-1)).toMatchObject({ op: "merge", source_text: "甲", translated_text: "một" });
});
it("creates and deletes segments through the command log", () => {
  const { draft, id } = createSegment(draftFromState(state), {
    start_ms: 2100,
    end_ms: 2400,
    source_text: "新",
  });
  expect(draft.segments.map((s) => s.id)).toEqual(["a", "b", id, "c"]);
  expect(draft.commands).toEqual([
    {
      op: "create",
      draft_id: id,
      start_ms: 2100,
      end_ms: 2400,
      source_text: "新",
      translated_text: null,
      voice_enabled: true,
    },
  ]);
  const deleted = deleteSegment(draft, id);
  expect(deleted.segments.map((s) => s.id)).toEqual(["a", "b", "c"]);
  expect(deleted.commands.at(-1)).toEqual({ op: "delete", id });
});
it("validateDraft reports overlap with server keys", () => {
  const d = patchSegment(draftFromState(state), "b", { start_ms: 900 });
  expect(validateDraft(d)).toHaveProperty(["segments[b].start_ms"]);
  expect(
    validateDraft(patchSegment(draftFromState(state), "c", { end_ms: 20000 })),
  ).toHaveProperty(["segments[c].end_ms"]);
  expect(
    validateDraft(patchSegment(draftFromState(state), "a", { end_ms: 0 })),
  ).toHaveProperty(["segments[a].end_ms"]);
  expect(validateDraft(draftFromState(state))).toEqual({});
});
it("toSaveRequest carries revision, extraction, commands, full render spec and only dirty localization", () => {
  const r = toSaveRequest(
    updateAudio(draftFromState(state), { voice_volume: 1.5 }),
  );
  expect(r).toMatchObject({
    expected_editor_revision: 4,
    expected_active_extraction_id: "ext-1",
    commands: [],
    render_spec: { audio: { voice_volume: 1.5 } },
  });
  expect("localization_settings" in r).toBe(false);
  const loc = {
    ...state.localization_settings!,
    voice: { ...state.localization_settings!.voice, voice_id: "vi-2" },
  };
  const withLoc = setLocalization(draftFromState(state), loc);
  expect(withLoc.localization_dirty).toBe(true);
  expect(toSaveRequest(withLoc).localization_settings).toEqual(loc);
  expect(
    setLocalization(withLoc, state.localization_settings!).localization_dirty,
  ).toBe(false);
});
it("keeps original audio and Vietnamese voice volumes independent", () => {
  const d = updateAudio(
    updateAudio(draftFromState(state), { original_volume: 0.3 }),
    { voice_volume: 1.8 },
  );
  expect([
    d.render_spec.audio.original_volume,
    d.render_spec.audio.voice_volume,
  ]).toEqual([0.3, 1.8]);
});
it("tracks dirtiness for segments, render spec and localization", () => {
  const d0 = draftFromState(state);
  expect(isDirty(d0)).toBe(false);
  expect(isDirty(updateSubtitleStyle(d0, { font_size_px: 60 }))).toBe(true);
  expect(
    isDirty(
      updateSubtitleStyle(updateSubtitleStyle(d0, { font_size_px: 60 }), {
        font_size_px: 48,
      }),
    ),
  ).toBe(false);
  expect(isDirty(removeMask(upsertMask(d0, MASK), MASK.id))).toBe(false);
  expect(
    upsertMask(upsertMask(d0, MASK), { ...MASK, enabled: false }).render_spec
      .masks,
  ).toEqual([{ ...MASK, enabled: false }]);
});
it("proposeSplitText prefers whitespace and falls back to character index", () => {
  expect(proposeSplitText("xin chào bạn nhé", 0.5)).toEqual([
    "xin chào",
    "bạn nhé",
  ]);
  expect(proposeSplitText("你好世界", 0.5)).toEqual(["你好", "世界"]);
});
it("insertLineBreak inserts \\n at the caret", () => {
  expect(insertLineBreak("ab", 1)).toBe("a\nb");
});
it("remapId follows the server id map", () => {
  expect(remapId("draft:1", { "draft:1": "uuid" })).toBe("uuid");
  expect(remapId("a", { "draft:1": "uuid" })).toBe("a");
});
it("sorts timing edits before adjacency, overlap validation, split and merge", () => {
  const moved = patchSegment(draftFromState(state), "a", {
    start_ms: 4000,
    end_ms: 5000,
  });
  expect(moved.segments.map((s) => s.id)).toEqual(["b", "c", "a"]);
  expect(validateDraft(moved)).toEqual({});
  expect(() => mergeSegments(moved, ["a", "b"])).toThrow(/ids/);
  expect(mergeSegments(moved, ["c", "a"]).draft.segments).toHaveLength(2);
  const overlapping = patchSegment(draftFromState(state), "a", {
    start_ms: 3000,
    end_ms: 4000,
  });
  expect(validateDraft(overlapping)).toHaveProperty(["segments[a].start_ms"]);
});
it("retains the status-sensitive source edit when typing returns to its original value", () => {
  let d = patchSegment(draftFromState(state), "a", { source_text: "changed" });
  d = patchSegment(d, "a", { source_text: "甲" });
  expect(d.commands).toEqual([
    { op: "patch", id: "a", source_text: "changed" },
    { op: "patch", id: "a", source_text: "甲" },
  ]);
  expect(d.segments[0].translation_status).toBe("stale");
});
it("validates text limits as Unicode code points", () => {
  const d = patchSegment(draftFromState(state), "a", {
    source_text: "😀".repeat(2000),
    translated_text: "😀".repeat(2000),
  });
  expect(validateDraft(d)).toEqual({});
  expect(
    validateDraft(patchSegment(d, "a", { source_text: "😀".repeat(2001) })),
  ).toHaveProperty(["segments[a].source_text"]);
});
it.each([
  (d: Record<string, unknown>) => {
    d.base = {};
  },
  (d: Record<string, unknown>) => {
    d.segments = [{}];
  },
  (d: Record<string, unknown>) => {
    d.commands = [{ op: "nope" }];
  },
  (d: Record<string, unknown>) => {
    d.commands = [{ op: "patch", id: "a", start_ms: "bad" }];
  },
  (d: Record<string, unknown>) => {
    d.render_spec = { ...state.render_spec, audio: null };
  },
  (d: Record<string, unknown>) => {
    d.localization_settings = { voice: {} };
  },
])("quarantines malformed v1 draft structures", (corrupt) => {
  const d: Record<string, unknown> = JSON.parse(
    serializeDraft(draftFromState(state)),
  );
  corrupt(d);
  expect(migrateDraft(d)).toBeNull();
});

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.1 };
it("rebaseDraft keeps segment commands and the owned spec, and takes the server revision", () => {
  const server0 = fixtureEditorState();
  let d = patchSegment(draftFromState(server0), "a", { translated_text: "mới" });
  d = { ...d, render_spec: { ...d.render_spec, subtitle_box: BOX } };
  const server1 = { ...server0, editor_revision: 5, render_spec: { ...server0.render_spec, subtitle_box: BOX } };
  const r = rebaseDraft(d, server1, { spec: true, localization: true });
  expect(r.expected_editor_revision).toBe(5);
  expect(r.commands).toEqual(d.commands);
  expect(isDirty(r)).toBe(true);
  expect(toSaveRequest(r).render_spec.subtitle_box).toEqual(BOX);
});
it("rebaseDraft takes the server spec and localization when the draft does not own them", () => {
  const server0 = fixtureEditorState();
  const d = updateAudio(draftFromState(server0), { voice_volume: 0.3 });
  const r = rebaseDraft(d, { ...server0, editor_revision: 5 }, { spec: false, localization: false });
  expect(r.render_spec.audio).toEqual(completeRenderSpec(server0.render_spec).audio);
  expect(isDirty(r)).toBe(false);
});
it("withServerReference replaces only the reference fields", () => {
  const base = fixtureEditorState().localization_settings!;
  const draft = { ...base, voice: { ...base.voice, provider: "f5", reference_artifact_id: null, reference_text: null } };
  const server = { ...base, voice: { ...base.voice, provider: "vizip", reference_asset_id: "as1", reference_artifact_id: "ar1", reference_sha256: "h", reference_text: "xin chào" } };
  const r = withServerReference(draft, server)!;
  expect(r.voice.provider).toBe("f5");
  expect([r.voice.reference_asset_id, r.voice.reference_artifact_id, r.voice.reference_sha256, r.voice.reference_text]).toEqual(["as1", "ar1", "h", "xin chào"]);
  expect(withServerReference(null, server)).toBeNull();
});

describe("stage mask windows match the export (tests/engine/test_render_plan.py)", () => {
  const rect = { x: 0.3, y: 0.82, width: 0.4, height: 0.04 };
  const BOX = { id: "cover", rect, mode: "blur" as const, blur_radius: 20, enabled: true };
  const specWith = (mask: Record<string, unknown>, over: Record<string, unknown> = {}) => {
    const { render_spec } = draftFromState(state);
    return { ...render_spec, masks: [{ ...BOX, ...mask }], subtitle_box: rect, subtitle_box_mask_id: "cover", ...over };
  };
  const seg = (start_ms: number, end_ms: number, region_id: string | null = null) =>
    ({ start_ms, end_ms, region_id, translated_text: "Xin chào" }) as never;
  const windows = (m: { keyframes?: { start_ms: number; end_ms: number }[] }) => (m.keyframes ?? []).map((k) => [k.start_ms, k.end_ms]);
  const frame = (start_ms: number, end_ms: number, glyph_height?: number) => ({ start_ms, end_ms, rect, ...(glyph_height === undefined ? {} : { glyph_height }) });

  it("a caption window is its keyframe: measured ones exactly, unmeasured ones up to 0.5 s longer, never into a neighbour", () => {
    const [m] = stageMasks(specWith({ keyframes: [frame(1000, 2000, 0.04), frame(5000, 6000), frame(100, 300)] }), []);
    expect(windows(m!)).toEqual([[1000, 2000], [4500, 6500], [0, 800]]);
    const [close] = stageMasks(specWith({ keyframes: [frame(1000, 2000), frame(2600, 3000)] }), []);
    expect(windows(close!)).toEqual([[500, 2100], [2100, 3500]]);
  });
  it("each keyframe keeps its own window (the overlay draws identical covers once)", () => {
    const [m] = stageMasks(specWith({ keyframes: [frame(500, 2000, 0.04), frame(2000, 3000, 0.04), frame(3500, 5000, 0.04)] }), []);
    expect(windows(m!)).toEqual([[500, 2000], [2000, 3000], [3500, 5000]]);
  });
  it("different rects never join, even when their windows overlap", () => {
    const other = { ...frame(1500, 3000, 0.04), rect: { ...rect, y: 0.7 } };
    const [m] = stageMasks(specWith({ keyframes: [frame(500, 2000, 0.04), other] }), []);
    expect(windows(m!)).toEqual([[500, 2000], [1500, 3000]]);
  });
  it("a box without keyframes: automatic around each line, the whole video when drawn or without timing", () => {
    const lines = [seg(1000, 2000), seg(5000, 6000)];
    const [auto] = stageMasks(specWith({}), lines);
    expect(windows(auto!)).toEqual([[500, 2500], [4500, 6500]]);
    expect(auto!.keyframes!.every((k) => k.rect === rect)).toBe(true);
    expect(stageMasks(specWith({}, { subtitle_box_user_set: true }), lines)[0]!.keyframes ?? []).toEqual([]);
    expect(stageMasks(specWith({}), [])[0]!.keyframes ?? []).toEqual([]);
    expect(windows(stageMasks(specWith({}), [seg(1000, 2000), seg(2400, 3000)])[0]!)).toEqual([[500, 3500]]);
  });
  it("followed captions are not stretched to their lines", () => {
    const spec = specWith({ captions: [frame(1200, 1400), frame(6000, 7000, 0.04)] }, { subtitle_cover: "follow" });
    const lines = [seg(1000, 2000), seg(5000, 8000)];
    const times = (cover: "main" | "follow") => (stageMasks({ ...spec, subtitle_cover: cover }, lines)[0]!.captions ?? []).map((k) => [k.start_ms, k.end_ms]);
    expect(times("follow")).toEqual([[700, 1900], [6000, 7000]]);
    expect(times("main")).toEqual([]);
  });
  it("a region mask is on exactly while its lines are", () => {
    const region = { id: "r1", mask_id: "cover", enabled: true, rect, kind: "label" as const, voice: false };
    const spec = specWith({}, { subtitle_box_mask_id: null, subtitle_regions: [region] });
    const lines = [seg(1000, 2000, "r1"), seg(2020, 3000, "r1"), seg(8000, 9000, "r1"), seg(0, 500)];
    const [m] = stageMasks(spec, lines);
    expect(windows(m!)).toEqual([[1000, 3000], [8000, 9000]]);
    expect(m!.keyframes![0]!.glyph_height).toBe(rect.height);
    expect(stageMasks(spec, [seg(0, 500)])).toEqual([]);
    expect(stageMasks({ ...spec, subtitle_regions: [{ ...region, enabled: false }] }, lines)).toEqual([]);
  });
  it("does not bridge a gap for a boxed regional style", () => {
    const region = { id: "r1", mask_id: "cover", enabled: true, rect, kind: "label" as const, voice: false,
      style: { ...state.render_spec.subtitle_style, background_rgba: "#000000CC" } };
    const spec = specWith({}, { subtitle_box_mask_id: null, subtitle_regions: [region] });
    const [m] = stageMasks(spec, [seg(1000, 2000, "r1"), seg(2020, 3000, "r1")]);
    expect(windows(m!)).toEqual([[1000, 2000], [2020, 3000]]);
  });
  it("in a region each line hides its own caption, not the whole region (engine region_caption)", () => {
    const region = { id: "r1", mask_id: "cover", enabled: true, rect, kind: "dialogue" as const, voice: true };
    const wide = { x: 0.35, y: 0.82, width: 0.3, height: 0.04 }, short = { x: 0.45, y: 0.82, width: 0.1, height: 0.04 };
    const keyframes = [
      { start_ms: 1000, end_ms: 2000, rect: wide, glyph_height: 0.03 },
      { start_ms: 2000, end_ms: 3000, rect: short, glyph_height: 0.03 },
    ];
    const lines = [seg(1000, 2000, "r1"), seg(2000, 3000, "r1")];
    const spec = specWith({ keyframes }, { subtitle_box_mask_id: null, subtitle_regions: [region] });
    const [m] = stageMasks(spec, lines);
    expect(windows(m!)).toEqual([[1000, 2000], [2000, 3000]]);
    expect(m!.keyframes!.map((k) => k.rect.width.toFixed(3))).toEqual(["0.300", "0.100"]);
    // Once the user moved the region, its covers go with it.
    const moved = { ...rect, y: 0.6 };
    const [after] = stageMasks({ ...spec, subtitle_regions: [{ ...region, rect: moved }] }, lines);
    expect(after!.keyframes!.map((k) => k.rect)).toEqual([moved]);
  });
  it("a dialogue region whose lines are all main lines covers each caption in its window (engine lineless_dialogue_masks)", () => {
    const region = { id: "r1", mask_id: "cover", enabled: true, rect, kind: "dialogue" as const, voice: true };
    const keyframes = [frame(1000, 2000, 0.03), frame(2000, 3500, 0.03)];
    const spec = specWith({ keyframes }, { subtitle_box_mask_id: null, subtitle_regions: [region] });
    const [m] = stageMasks(spec, [seg(900, 3400)]);
    expect(windows(m!)).toEqual([[1000, 2000], [2000, 3500]]);
    expect(m!.keyframes!.every((k) => k.rect === rect)).toBe(true);
    // A name region keeps its text, and a hidden region or mask shows no cover.
    expect(stageMasks({ ...spec, subtitle_regions: [{ ...region, kind: "label" as const }] }, [seg(900, 3400)])).toEqual([]);
    expect(stageMasks({ ...spec, subtitle_regions: [{ ...region, enabled: false }] }, [seg(900, 3400)])).toEqual([]);
    expect(stageMasks(specWith({ keyframes, enabled: false }, { subtitle_box_mask_id: null, subtitle_regions: [region] }), [])).toEqual([]);
  });
});

it("a draft kept from a version without zoom, trim and added music opens unchanged", () => {
  const d = draftFromState(state);
  const old = JSON.parse(serializeDraft(d));
  for (const spec of [old.render_spec, old.base.render_spec]) {
    for (const k of ["zoom", "trim_start_ms", "trim_end_ms"]) delete spec.transform[k];
    for (const k of ["music_artifact_id", "music_name", "music_volume"]) delete spec.audio[k];
  }
  const opened = migrateDraft(old)!;
  expect(opened.render_spec).toEqual(d.render_spec);
  expect(isDirty(opened)).toBe(false);
});
it("clamps a trim to the video like the engine", () => {
  expect(trimWindow({ trim_start_ms: 0, trim_end_ms: null }, 10_000)).toEqual({ startMs: 0, endMs: 10_000 });
  expect(trimWindow({ trim_start_ms: 2_000, trim_end_ms: 6_000 }, 10_000)).toEqual({ startMs: 2_000, endMs: 6_000 });
  expect(trimWindow({ trim_start_ms: 50_000, trim_end_ms: 60_000 }, 10_000)).toEqual({ startMs: 9_500, endMs: 10_000 });
});

// --- library placement, applied style fields and library copies (F1) ---------------------------

const PLACEMENT = { mode: "anchor" as const, anchor: "bottom_right" as const, margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 };
const MARK: Watermark = {
  id: "w1", kind: "image", text: null, image_artifact_id: "img-1", rect: { x: 0.8, y: 0.9, width: 0.15, height: 0.08 },
  opacity: 1, enabled: true, placement: PLACEMENT,
};
const withMarks = (marks: Watermark[]) => fixtureEditorState({ render_spec: { ...fixtureEditorState().render_spec, watermarks: marks } });

describe("placement", () => {
  it("a watermark with a placement round-trips from server state to draft and back without being dirty", () => {
    const s = withMarks([MARK]);
    const d = draftFromState(s);
    expect(d.render_spec.watermarks[0]!.placement).toEqual(PLACEMENT);
    expect(isDirty(d)).toBe(false);
    expect(toSaveRequest(d).render_spec!.watermarks![0]!.placement).toEqual(PLACEMENT);
    expect(isDirty(migrateDraft(JSON.parse(serializeDraft(d)))!)).toBe(false);
  });
});

describe("pending applied style fields", () => {
  const withApplied = (fields: string[]) => ({ ...draftFromState(state), library_style_fields: fields });

  it("starts empty, and a non-empty set alone is an unsaved change", () => {
    expect(draftFromState(state).library_style_fields).toEqual([]);
    expect(isDirty(draftFromState(state))).toBe(false);
    expect(isDirty(withApplied(["font_size_px"]))).toBe(true);
  });
  it("editing an applied field removes it from the set, other edits keep it", () => {
    const d = withApplied(["font_size_px", "primary_color"]);
    expect(updateSubtitleStyle(d, { font_size_px: 77 }).library_style_fields).toEqual(["primary_color"]);
    expect(updateSubtitleStyle(d, { font_size_px: d.render_spec.subtitle_style.font_size_px }).library_style_fields)
      .toEqual(["font_size_px", "primary_color"]);
    expect(updateTransform(d, { mirror: true }).library_style_fields).toEqual(["font_size_px", "primary_color"]);
  });
  it("pruneLibraryStyleFields drops exactly the fields whose value changed", () => {
    const a = state.render_spec.subtitle_style!;
    expect(pruneLibraryStyleFields(["font_size_px", "outline_px"], a, { ...a, outline_px: a.outline_px + 1 })).toEqual(["font_size_px"]);
    const same = ["font_size_px"];
    expect(pruneLibraryStyleFields(same, a, { ...a })).toBe(same);
  });
  it("undo and redo restore the set", () => {
    let h = createHistory(draftFromState(state));
    h = record(h, { ...h.present, library_style_fields: ["font_size_px"] });
    h = record(h, updateSubtitleStyle(h.present, { font_size_px: 70 }));
    expect(h.present.library_style_fields).toEqual([]);
    h = undo(h);
    expect(h.present.library_style_fields).toEqual(["font_size_px"]);
    h = undo(h);
    expect(h.present.library_style_fields).toEqual([]);
    h = redo(h);
    expect(h.present.library_style_fields).toEqual(["font_size_px"]);
  });
  it("is kept by serialize/migrate; a draft stored before it existed gets an empty set", () => {
    const d = withApplied(["font_size_px"]);
    expect(migrateDraft(JSON.parse(serializeDraft(d)))!.library_style_fields).toEqual(["font_size_px"]);
    const old = JSON.parse(serializeDraft(draftFromState(state)));
    delete old.library_style_fields;
    expect(migrateDraft(old)!.library_style_fields).toEqual([]);
    expect(migrateDraft({ ...old, library_style_fields: "x" })!.library_style_fields).toEqual([]);
  });
  it("is sent on the save request only when it holds fields", () => {
    expect(toSaveRequest(withApplied(["font_size_px"])).library_style_fields).toEqual(["font_size_px"]);
    expect("library_style_fields" in toSaveRequest(draftFromState(state))).toBe(false);
  });
  it("a rebase that takes the server's spec drops the set, one that keeps the spec keeps it", () => {
    const d = withApplied(["font_size_px"]);
    const server = { ...state, editor_revision: 5 };
    expect(rebaseDraft(d, server, { spec: true, localization: false }).library_style_fields).toEqual(["font_size_px"]);
    expect(rebaseDraft(d, server, { spec: false, localization: false }).library_style_fields).toEqual([]);
  });
});

describe("library copies of a draft watermark", () => {
  const FROM_LIB = { ...MARK, library_id: "lib-1", font_artifact_id: "font-1" } as Watermark;
  const draftWith = (marks: Watermark[]) => draftFromState(withMarks(marks));

  it("library_id is UI-only: it is not a change, and it never reaches a save request", () => {
    const base = withMarks([MARK]);
    const d = { ...draftFromState(base), render_spec: { ...draftFromState(base).render_spec, watermarks: [{ ...MARK, library_id: "lib-1" } as Watermark] } };
    expect(libraryIdOf(d.render_spec.watermarks[0]!)).toBe("lib-1");
    expect(isDirty(d)).toBe(false);
    expect(JSON.stringify(toSaveRequest(d))).not.toContain("library_id");
    expect(libraryIdOf(migrateDraft(JSON.parse(serializeDraft(d)))!.render_spec.watermarks[0]!)).toBe("lib-1");
  });
  it("finds the library watermarks whose image or font is no longer a project asset", () => {
    const spec = draftWith([FROM_LIB, { ...MARK, id: "w2" }]).render_spec;
    expect(missingLibraryCopies(spec, new Set()).map((w) => w.id)).toEqual(["w1"]);
    expect(missingLibraryCopies(spec, new Set(["img-1"])).map((w) => w.id)).toEqual(["w1"]);
    expect(missingLibraryCopies(spec, new Set(["img-1", "font-1"]))).toEqual([]);
    // A watermark that did not come from the library is never re-copied.
    expect(missingLibraryCopies(draftWith([MARK]).render_spec, new Set())).toEqual([]);
  });
  it("swaps in the new artifact ids and keeps the watermark's id and edits", () => {
    const d = draftWith([{ ...FROM_LIB, opacity: 0.4 } as Watermark]);
    const next = swapWatermarkArtifacts(d, FROM_LIB, { image_artifact_id: "img-2", font_artifact_id: "font-2" });
    expect(next.render_spec.watermarks[0]).toMatchObject({ id: "w1", opacity: 0.4, image_artifact_id: "img-2", font_artifact_id: "font-2", library_id: "lib-1" });
    expect(swapWatermarkArtifacts(d, { ...FROM_LIB, id: "nope" }, { image_artifact_id: "img-2" })).toBe(d);
  });
});
