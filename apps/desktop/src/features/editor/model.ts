// EditorDraft v1: committed base + command log + RenderSpec (M7 Task 7, canonical Task 10 part 1).
// Every function is pure: it returns a new object, never mutates its input, and shares unchanged branches.
import type {
  AudioMix,
  EditorSaveRequest,
  EditorSegment,
  EditorState,
  LocalizationSettings,
  Mask,
  PatchCommand,
  RenderSpecValue,
  ReviewStatus,
  SubtitleStyle,
  Transform,
  TranslationStatus,
  Watermark,
} from "@/lib/api/types";
import { translate } from "@/i18n";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { CAPTION_SAMPLE_STEP_MS, captionWindows } from "./preview/cover";

export const EDITOR_DRAFT_SCHEMA_VERSION = 1 as const;
export type SegmentCommand = NonNullable<EditorSaveRequest["commands"]>[number];
export type LibrarySubtitleFont = { library_id: string; artifact_id: string };

/** RenderSpecValue with every section present and draft-only provenance for a copied subtitle font. */
export type DraftRenderSpec = Required<RenderSpecValue> & { library_subtitle_font?: LibrarySubtitleFont };

export interface DraftSegment {
  id: string; // durable UUID or "draft:<n>"
  start_ms: number;
  end_ms: number;
  source_text: string;
  translated_text: string | null;
  voice_enabled: boolean;
  region_id: string | null;
  translation_status: TranslationStatus;
  review_status: ReviewStatus;
  committed: EditorSegment | null; // base row when the id is durable
}
export interface EditorDraft {
  schema_version: 1;
  project_id: string;
  source_id: string;
  base: EditorState;
  expected_editor_revision: number;
  expected_active_extraction_id: string | null;
  segments: readonly DraftSegment[]; // sorted by start_ms
  commands: readonly SegmentCommand[];
  render_spec: DraftRenderSpec;
  localization_settings: LocalizationSettings | null;
  localization_dirty: boolean;
  next_draft_seq: number;
  /** Subtitle style fields a library style or an applied preset set and that were not edited since: the engine does not count
   *  them as the user's (design 7.6). Edited fields leave the set. Sent on save; it makes an ownership-only change unsaved. */
  library_style_fields: string[];
}

/** A watermark of a draft. `library_id` is UI-only: the library item the user took it from, so a draft whose copy was cleaned
 *  up can copy it again. The engine never sees it (see `stripSpecUi`). */
export type DraftWatermark = Watermark & { library_id?: string | null };
export const libraryIdOf = (w: Watermark): string | null => (w as DraftWatermark).library_id ?? null;
export const withLibraryId = (w: Watermark, libraryId: string): DraftWatermark => ({ ...w, library_id: libraryId });
/** The watermark as the engine knows it. */
export function stripWatermarkUi(w: Watermark): Watermark {
  if (!("library_id" in w)) return w;
  const rest = { ...w } as DraftWatermark;
  delete rest.library_id;
  return rest;
}
/** The spec as the engine knows it. The same object when there are no draft-only fields. */
export function stripSpecUi<S extends { watermarks?: readonly Watermark[] | null; library_subtitle_font?: LibrarySubtitleFont }>(spec: S): S {
  const hasLibraryMarks = spec.watermarks?.some((w) => "library_id" in w);
  if (!hasLibraryMarks && !("library_subtitle_font" in spec)) return spec;
  const rest = { ...spec };
  delete rest.library_subtitle_font;
  if (hasLibraryMarks) rest.watermarks = spec.watermarks!.map(stripWatermarkUi);
  return rest;
}

/** A draft operation the server would reject; `field` is the server's field name (e.g. `at_ms`, `ids`). */
export class DraftError extends Error {
  field: string;
  constructor(field: string, message: string) {
    super(`${field}: ${message}`);
    this.name = "DraftError";
    this.field = field;
  }
}

export type SegmentPatch = Partial<
  Pick<
    DraftSegment,
    | "start_ms"
    | "end_ms"
    | "source_text"
    | "translated_text"
    | "voice_enabled"
    | "review_status"
  >
>;
type TextPart = { source_text: string; translated_text: string | null };

const MAX_TEXT = 2000;

export function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (
    typeof a !== "object" ||
    typeof b !== "object" ||
    a === null ||
    b === null
  )
    return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a) && Array.isArray(b))
    return a.length === b.length && a.every((v, i) => deepEqual(v, b[i]));
  const ra = a as Record<string, unknown>;
  const rb = b as Record<string, unknown>;
  const ka = Object.keys(ra).filter((k) => ra[k] !== undefined);
  const kb = Object.keys(rb).filter((k) => rb[k] !== undefined);
  return ka.length === kb.length && ka.every((k) => deepEqual(ra[k], rb[k]));
}

export function completeRenderSpec(spec: Partial<DraftRenderSpec>): DraftRenderSpec {
  return {
    subtitle_style:
      spec.subtitle_style ??
      structuredClone(DEFAULT_RENDER_SPEC.subtitle_style),
    // Plan B: the per-video subtitle box and its linked blur mask must survive editor saves.
    subtitle_box: spec.subtitle_box ?? null,
    subtitle_box_mask_id: spec.subtitle_box_mask_id ?? null,
    subtitle_cover: spec.subtitle_cover ?? "main",
    // Owned by the engine: loaded, kept and sent back as is.
    user_style_fields: spec.user_style_fields ?? [],
    subtitle_box_user_set: spec.subtitle_box_user_set ?? false,
    subtitle_regions: spec.subtitle_regions ?? [],
    masks: spec.masks ?? [],
    watermarks: spec.watermarks ?? [],
    // Field by field: a draft kept from an older version of the app lacks the newer settings.
    transform: { ...DEFAULT_RENDER_SPEC.transform, ...spec.transform },
    audio: { ...DEFAULT_RENDER_SPEC.audio, ...spec.audio },
    output: spec.output ?? structuredClone(DEFAULT_RENDER_SPEC.output),
    ...(spec.library_subtitle_font ? { library_subtitle_font: spec.library_subtitle_font } : {}),
  };
}

const statusFor = (translated: string | null): TranslationStatus =>
  translated === null ? "pending" : "complete";
const byStart = (a: DraftSegment, b: DraftSegment) =>
  a.start_ms - b.start_ms || a.end_ms - b.end_ms;

function fromCommitted(s: EditorSegment): DraftSegment {
  return {
    id: s.id,
    start_ms: s.start_ms,
    end_ms: s.end_ms,
    source_text: s.source_text,
    translated_text: s.translated_text,
    voice_enabled: s.voice_enabled,
    region_id: s.region_id ?? null,
    translation_status: s.translation_status,
    review_status: s.review_status,
    committed: s,
  };
}

export function draftFromState(state: EditorState): EditorDraft {
  return {
    schema_version: EDITOR_DRAFT_SCHEMA_VERSION,
    project_id: state.project_id,
    source_id: state.source_id,
    base: state,
    expected_editor_revision: state.editor_revision,
    expected_active_extraction_id: state.active_extraction_id,
    segments: [...state.segments].map(fromCommitted).sort(byStart),
    commands: [],
    render_spec: completeRenderSpec(state.render_spec),
    localization_settings: state.localization_settings,
    localization_dirty: false,
    next_draft_seq: 1,
    library_style_fields: [],
  };
}

/** The spec part of a draft differs from its base, or style fields wait to be released from the user's ownership. */
export function specDirty(d: EditorDraft): boolean {
  return (
    d.library_style_fields.length > 0 ||
    !deepEqual(stripSpecUi(d.render_spec), completeRenderSpec(d.base.render_spec))
  );
}

export function isDirty(d: EditorDraft): boolean {
  return d.commands.length > 0 || d.localization_dirty || specDirty(d);
}

/** `fields` without those whose value differs between two styles: the user (or a later apply) changed them. The same array when none did. */
export function pruneLibraryStyleFields(fields: readonly string[], before: SubtitleStyle, after: SubtitleStyle): string[] {
  const b = before as unknown as Record<string, unknown>;
  const a = after as unknown as Record<string, unknown>;
  const kept = fields.filter((f) => deepEqual(b[f], a[f]));
  return kept.length === fields.length ? (fields as string[]) : kept;
}

function findSegment(d: EditorDraft, id: string, field = "id"): DraftSegment {
  const s = d.segments.find((x) => x.id === id);
  if (!s) throw new DraftError(field, `unknown segment ${id}`);
  return s;
}
const withSegments = (
  d: EditorDraft,
  segments: DraftSegment[],
  command: SegmentCommand,
  extra: Partial<EditorDraft> = {},
): EditorDraft => ({
  ...d,
  ...extra,
  segments: [...segments].sort(byStart),
  commands: [...d.commands, command],
});

// --- segment operations ---------------------------------------------------------------------

const TEXT_ONLY: ReadonlyArray<ReadonlyArray<keyof SegmentPatch>> = [
  ["source_text"],
  ["translated_text"],
];
const TIMING: ReadonlySet<keyof SegmentPatch> = new Set(["start_ms", "end_ms"]);

/** Coalescing only for identical field sets of one text field, or purely timing fields. */
function coalescible(keys: (keyof SegmentPatch)[]): boolean {
  if (TEXT_ONLY.some((t) => t.length === keys.length && t[0] === keys[0]))
    return true;
  return keys.length > 0 && keys.every((k) => TIMING.has(k));
}
const patchKeys = (c: PatchCommand) =>
  (Object.keys(c) as (keyof PatchCommand)[])
    .filter((k) => k !== "op" && k !== "id")
    .sort() as (keyof SegmentPatch)[];

/** Applies the server's Task 2 status rules so the UI shows the predicted status before save. */
function applyPatch(s: DraftSegment, patch: SegmentPatch): DraftSegment {
  const next: DraftSegment = { ...s, ...patch };
  const edited = ["start_ms", "end_ms", "source_text", "translated_text"].some(
    (k) => k in patch,
  );
  if ("source_text" in patch && !("translated_text" in patch))
    next.translation_status = "stale";
  if ("translated_text" in patch)
    next.translation_status = statusFor(patch.translated_text ?? null);
  if (patch.review_status === "approved" && next.translated_text?.trim()
    && ["stale", "context_stale"].includes(next.translation_status))
    next.translation_status = "complete";
  if (!("review_status" in patch) && edited) next.review_status = "edited";
  return next;
}

export function patchSegment(
  d: EditorDraft,
  id: string,
  patch: SegmentPatch,
): EditorDraft {
  const s = findSegment(d, id);
  const changed: SegmentPatch = {};
  for (const [k, v] of Object.entries(patch) as [
    keyof SegmentPatch,
    unknown,
  ][]) {
    const confirmsTranslation = k === "review_status" && v === "approved"
      && !!s.translated_text?.trim() && ["stale", "context_stale"].includes(s.translation_status);
    if (v === undefined || (s[k] === v && !confirmsTranslation)) continue;
    (changed as Record<string, unknown>)[k] = v;
  }
  const keys = (Object.keys(changed) as (keyof SegmentPatch)[]).sort();
  if (keys.length === 0) return d;
  const segments = d.segments.map((x) =>
    x.id === id ? applyPatch(x, changed) : x,
  );
  const last = d.commands.at(-1);
  // A changed-then-restored patch still changes review/translation provenance. Keep both
  // commands when collapsing would turn the run into a server-side no-op.
  const beforeLast = s.committed
    ? ({ ...s.committed } as Record<string, unknown>)
    : null;
  if (beforeLast)
    for (const c of d.commands.slice(0, -1)) {
      if (c.op === "patch" && c.id === id) Object.assign(beforeLast, c);
    }
  const reverting =
    beforeLast === null || keys.some((key) => changed[key] === beforeLast[key]);
  if (
    last &&
    last.op === "patch" &&
    last.id === id &&
    !reverting &&
    coalescible(keys) &&
    deepEqual(patchKeys(last), keys)
  ) {
    return {
      ...d,
      segments: [...segments].sort(byStart),
      commands: [...d.commands.slice(0, -1), { ...last, ...changed }],
    };
  }
  return {
    ...d,
    segments: [...segments].sort(byStart),
    commands: [...d.commands, { op: "patch", id, ...changed }],
  };
}

function nextId(d: EditorDraft, offset = 0): string {
  return `draft:${d.next_draft_seq + offset}`;
}
function newSegment(
  id: string,
  start_ms: number,
  end_ms: number,
  part: TextPart,
  voice_enabled: boolean,
): DraftSegment {
  return {
    id,
    start_ms,
    end_ms,
    source_text: part.source_text,
    translated_text: part.translated_text,
    voice_enabled,
    region_id: null,
    translation_status: statusFor(part.translated_text),
    review_status: "edited",
    committed: null,
  };
}

export function createSegment(
  d: EditorDraft,
  input: {
    start_ms: number;
    end_ms: number;
    source_text: string;
    translated_text?: string | null;
  },
): { draft: EditorDraft; id: string } {
  const id = nextId(d);
  const translated_text = input.translated_text ?? null;
  const seg = newSegment(
    id,
    input.start_ms,
    input.end_ms,
    { source_text: input.source_text, translated_text },
    true,
  );
  const command: SegmentCommand = {
    op: "create",
    draft_id: id,
    start_ms: input.start_ms,
    end_ms: input.end_ms,
    source_text: input.source_text,
    translated_text,
    voice_enabled: true,
  };
  return {
    draft: withSegments(d, [...d.segments, seg], command, {
      next_draft_seq: d.next_draft_seq + 1,
    }),
    id,
  };
}

export function splitSegment(
  d: EditorDraft,
  id: string,
  at_ms: number,
  left: TextPart,
  right: TextPart,
): { draft: EditorDraft; leftId: string; rightId: string } {
  const s = findSegment(d, id);
  if (!(s.start_ms < at_ms && at_ms < s.end_ms))
    throw new DraftError(
      "at_ms",
      "split time must be strictly inside the segment",
    );
  const leftId = nextId(d);
  const rightId = nextId(d, 1);
  const segments = d.segments.filter((x) => x.id !== id);
  segments.push(
    newSegment(leftId, s.start_ms, at_ms, left, s.voice_enabled),
    newSegment(rightId, at_ms, s.end_ms, right, s.voice_enabled),
  );
  const command: SegmentCommand = {
    op: "split",
    id,
    at_ms,
    left: {
      draft_id: leftId,
      source_text: left.source_text,
      translated_text: left.translated_text,
    },
    right: {
      draft_id: rightId,
      source_text: right.source_text,
      translated_text: right.translated_text,
    },
  };
  return {
    draft: withSegments(d, segments, command, {
      next_draft_seq: d.next_draft_seq + 2,
    }),
    leftId,
    rightId,
  };
}

/** The same subtitle twice in a row: the same reading, or two readings with one translation. */
export function isRepeat(a: EditorDraft["segments"][number], b: EditorDraft["segments"][number]): boolean {
  const [first, second] = [(a.translated_text ?? "").trim(), (b.translated_text ?? "").trim()];
  return first === second && (first !== "" || a.source_text.trim() === b.source_text.trim());
}

/** Merge a repeat into one line. It is one subtitle read twice, so the fuller reading stays instead of both. */
export function mergeRepeat(d: EditorDraft, ids: readonly string[]): { draft: EditorDraft; id: string } {
  const readings = d.segments.filter((s) => ids.includes(s.id)).map((s) => s.source_text);
  return mergeSegments(d, ids, readings.reduce((best, text) => text.trim().length > best.trim().length ? text : best, ""));
}

/** A caption read twice continues at once; the same words after a pause are said again. */
const REPEAT_GAP_MS = 1000;
/** Every run of neighbouring lines that repeat one subtitle, as ids in order. */
export function repeatRuns(segments: EditorDraft["segments"]): string[][] {
  const runs: string[][] = [];
  let run: string[] = [];
  segments.forEach((s, i) => {
    const prev = segments[i - 1];
    if (prev && isRepeat(prev, s) && s.start_ms - prev.end_ms <= REPEAT_GAP_MS) {
      if (!run.length) runs.push(run = [prev.id]);
      run.push(s.id);
    } else run = [];
  });
  return runs;
}

/** Merge every run of repeats in the video, as one change to undo. */
export function mergeAllRepeats(d: EditorDraft): EditorDraft {
  return repeatRuns(d.segments).reduce((next, ids) => mergeRepeat(next, ids).draft, d);
}

export function mergeSegments(
  d: EditorDraft,
  ids: readonly string[],
  source?: string,
): { draft: EditorDraft; id: string } {
  if (ids.length < 2 || new Set(ids).size !== ids.length)
    throw new DraftError("ids", "merge needs at least two distinct segments");
  const positions = ids.map((x) => d.segments.findIndex((s) => s.id === x));
  if (positions.some((p) => p < 0))
    throw new DraftError("ids", "unknown segment");
  if (!positions.every((p, i) => p === positions[0] + i))
    throw new DraftError(
      "ids",
      "merge needs adjacent segments in ascending order",
    );
  const parents = positions.map((p) => d.segments[p]);
  const translated = parents
    .map((s) => s.translated_text)
    .filter((t): t is string => t !== null)
    .filter((t, i, values) => i === 0 || t.trim() !== values[i - 1].trim());
  const part: TextPart = {
    source_text: source ?? parents.map((s) => s.source_text)
      .filter((t, i, values) => i === 0 || t.trim() !== values[i - 1].trim()).join(""),
    translated_text: translated.length ? translated.join(" ") : null,
  };
  const id = nextId(d);
  const merged = newSegment(
    id,
    parents[0].start_ms,
    parents[parents.length - 1].end_ms,
    part,
    parents.some((s) => s.voice_enabled),
  );
  const segments = [...d.segments.filter((s) => !ids.includes(s.id)), merged];
  const command: SegmentCommand = {
    op: "merge",
    ids: [...ids],
    draft_id: id,
    source_text: part.source_text,
    translated_text: part.translated_text,
  };
  return {
    draft: withSegments(d, segments, command, {
      next_draft_seq: d.next_draft_seq + 1,
    }),
    id,
  };
}

export function deleteSegment(d: EditorDraft, id: string): EditorDraft {
  findSegment(d, id);
  return withSegments(
    d,
    d.segments.filter((s) => s.id !== id),
    { op: "delete", id },
  );
}

/** Splits at the whitespace nearest to fraction*length, else at the character index round(fraction*length). */
export function proposeSplitText(
  text: string,
  fraction: number,
): [string, string] {
  const chars = Array.from(text);
  const target = Math.round(Math.min(1, Math.max(0, fraction)) * chars.length);
  const window = 0.2 * chars.length;
  let best = -1;
  chars.forEach((c, i) => {
    if (
      /\s/.test(c) &&
      Math.abs(i - target) <= window &&
      (best < 0 || Math.abs(i - target) < Math.abs(best - target))
    )
      best = i;
  });
  if (best >= 0)
    return [
      chars.slice(0, best).join("").trimEnd(),
      chars
        .slice(best + 1)
        .join("")
        .trimStart(),
    ];
  return [chars.slice(0, target).join(""), chars.slice(target).join("")];
}

export function insertLineBreak(text: string, caret: number): string {
  const at = Math.min(text.length, Math.max(0, caret));
  return `${text.slice(0, at)}\n${text.slice(at)}`;
}

// --- render spec and localization -------------------------------------------------------------

function withSpec<K extends keyof DraftRenderSpec>(
  d: EditorDraft,
  key: K,
  value: DraftRenderSpec[K],
): EditorDraft {
  if (deepEqual(d.render_spec[key], value)) return d;
  return { ...d, render_spec: { ...d.render_spec, [key]: value } };
}
export function updateSubtitleStyle(
  d: EditorDraft,
  patch: Partial<SubtitleStyle>,
): EditorDraft {
  const next = withSpec(d, "subtitle_style", {
    ...d.render_spec.subtitle_style,
    ...patch,
  });
  if (next === d) return d;
  // A field the user edits is theirs again.
  return {
    ...next,
    library_style_fields: pruneLibraryStyleFields(d.library_style_fields, d.render_spec.subtitle_style, next.render_spec.subtitle_style),
  };
}
function upsertById<T extends { id: string }>(
  list: readonly T[],
  item: T,
): T[] {
  return list.some((x) => x.id === item.id)
    ? list.map((x) => (x.id === item.id ? item : x))
    : [...list, item];
}
export function upsertMask(d: EditorDraft, mask: Mask): EditorDraft {
  return withSpec(d, "masks", upsertById(d.render_spec.masks, mask));
}
/** The captions the cover and the Vietnamese lines follow; empty: both stay in the subtitle box. */
export function followedCaptions(spec: DraftRenderSpec): NonNullable<Mask["captions"]> {
  if (spec.subtitle_cover !== "follow") return [];
  return spec.masks.find((m) => m.id === spec.subtitle_box_mask_id)?.captions ?? [];
}
/** As the export (engine media/render/caption_cover.py): a keyframe without a measured glyph height gets up to this much more at both ends. */
export { CAPTION_SAMPLE_STEP_MS };
/** Without caption positions, a subtitle line's burned-in caption may outlast its timing. */
export const LINE_TAIL_MS = 500;
/** Windows this close are one: an end and a start rounded to different milliseconds. */
export const WINDOW_TOUCH_MS = 40;
type Keyframe = NonNullable<Mask["keyframes"]>[number];
/** The keyframes with the times their covers are on (preview/cover.ts `captionWindows`). */
function timed(keyframes: readonly Keyframe[]): Keyframe[] {
  const windows = captionWindows(keyframes);
  return keyframes.map((k, i) => ({ ...k, start_ms: windows[i]![0], end_ms: windows[i]![1] }));
}
/** Overlapping or touching spans as one. */
function mergedSpans(spans: readonly (readonly [number, number])[]): [number, number][] {
  const out: [number, number][] = [];
  for (const [start, end] of [...spans].sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
    if (end <= start) continue;
    const last = out[out.length - 1];
    if (last && start <= last[1] + WINDOW_TOUCH_MS) last[1] = Math.max(last[1], end);
    else out.push([start, end]);
  }
  return out;
}
/**
 * The masks as the export times them (the rects come from preview/cover.ts):
 * - a caption keyframe is on exactly from its start to its end (unmeasured ones up to 0.5 s longer at each end, never into the next caption's), never stretched to a line;
 * - a box without keyframes is on the whole video when the user drew it (or no line is timed), else around each line
 *   (0.5 s before and after); those windows carry `glyph_height: 0`: where the caption is in the box is unknown;
 * - a region mask is on while its lines are.
 */
export function stageMasks(spec: DraftRenderSpec, segments: EditorDraft["segments"]): Mask[] {
  const captions = followedCaptions(spec);
  const main = segments.filter((s) => s.region_id == null);
  return spec.masks.flatMap((m) => {
    const region = spec.subtitle_regions.find((r) => r.mask_id === m.id);
    if (region) {
      if (!region.enabled) return [];
      const lines = segments.filter((s) => s.region_id === region.id && s.end_ms > s.start_ms);
      if (!lines.length) {
        // A dialogue region whose lines are back in the main track: the main lines replace its
        // captions, so each is covered where it is (engine `lineless_dialogue_masks`).
        if (region.kind !== "dialogue" || !m.enabled || !m.keyframes?.length) return [];
        return [{ ...m, captions: [], keyframes: timed(m.keyframes).filter((k) => k.end_ms > k.start_ms) }];
      }
      // One line's glyph height: the OCR track's (its keyframes'), else the region's height (engine `region_glyph`).
      const heights = (m.keyframes ?? []).flatMap((k) => (k.glyph_height != null ? [k.glyph_height] : [])).sort((a, b) => a - b);
      const glyph = heights.length ? heights[Math.floor(heights.length / 2)]! : region.rect.height;
      // Each line hides the caption it replaces where OCR measured it; the whole region without that,
      // or once the user moved the region (engine `region_caption`).
      const same = (["x", "y", "width", "height"] as const).every((f) => m.rect[f] === region.rect[f]);
      const measured = same ? (m.keyframes ?? []).filter((k) => k.glyph_height != null) : [];
      const covers = lines.map(({ start_ms, end_ms }) => {
        const own = measured.filter((k) => k.start_ms < end_ms && k.end_ms > start_ms);
        if (!own.length) return { start_ms, end_ms, rect: region.rect, glyph_height: glyph };
        const x = Math.min(...own.map((k) => k.rect.x)), y = Math.min(...own.map((k) => k.rect.y));
        const right = Math.max(...own.map((k) => k.rect.x + k.rect.width)), bottom = Math.max(...own.map((k) => k.rect.y + k.rect.height));
        const sizes = own.map((k) => k.glyph_height!).sort((a, b) => a - b);
        return { start_ms, end_ms, rect: { x, y, width: right - x, height: bottom - y }, glyph_height: sizes[Math.floor(sizes.length / 2)]! };
      }).sort((a, b) => a.start_ms - b.start_ms || a.end_ms - b.end_ms);
      // Lines on the same place that touch are one cover, as in the export.
      const keyframes: typeof covers = [];
      const touchMs = (region.style ?? spec.subtitle_style).background_rgba != null ? 0 : WINDOW_TOUCH_MS;
      for (const k of covers) {
        const last = keyframes[keyframes.length - 1];
        const joined = last && k.start_ms <= last.end_ms + touchMs && k.glyph_height === last.glyph_height
          && (["x", "y", "width", "height"] as const).every((f) => k.rect[f] === last.rect[f]);
        if (joined) last.end_ms = Math.max(last.end_ms, k.end_ms);
        else keyframes.push(k);
      }
      return [{ ...m, keyframes }];
    }
    const plain = m.captions?.length ? { ...m, captions: [] } : m;
    if (m.id === spec.subtitle_box_mask_id) {
      // Each keyframe's own window; the Studio shows identical covers once (as the engine joins them).
      if (captions.length) return [{ ...m, captions: timed(captions).filter((k) => k.end_ms > k.start_ms) }];
      if (m.keyframes?.length) return [{ ...plain, keyframes: timed(m.keyframes).filter((k) => k.end_ms > k.start_ms) }];
      const lines = main.filter((s) => s.translated_text?.trim() && s.end_ms > s.start_ms);
      if (spec.subtitle_style.background_rgba != null && lines.length) {
        // Under a line with a background: around each line, cut to its box (in OverlayLayer).
        return [{ ...plain, keyframes: lines.map((s) => ({
          start_ms: Math.max(0, s.start_ms - CAPTION_SAMPLE_STEP_MS), end_ms: s.end_ms + LINE_TAIL_MS, rect: m.rect, glyph_height: 0,
        })) }];
      }
      if (spec.subtitle_box_user_set || !main.length) return [plain];
      const spans = mergedSpans(main.map((s) => [Math.max(0, s.start_ms - CAPTION_SAMPLE_STEP_MS), s.end_ms + LINE_TAIL_MS] as const));
      return [{ ...plain, keyframes: spans.map(([start_ms, end_ms]) => ({ start_ms, end_ms, rect: m.rect, glyph_height: 0 })) }];
    }
    return [m.keyframes?.length ? { ...plain, keyframes: timed(m.keyframes) } : plain];
  });
}
/** Put a detected subtitle region on the box and its linked blur (timed by the captions). */
export function applySubtitleRegion(
  d: EditorDraft,
  region: Mask["rect"],
  keyframes: NonNullable<Mask["keyframes"]>,
): EditorDraft {
  const spec = d.render_spec;
  const linkedId = spec.subtitle_box_mask_id;
  const linked = spec.masks.find((m) => m.id === linkedId);
  const mask: Mask = linked
    ? { ...linked, rect: region, keyframes: linked.enabled ? keyframes : [] }
    : { id: crypto.randomUUID(), rect: region, mode: "blur", fill_rgba: null, blur_radius: 20, enabled: true, keyframes };
  const withBox = withSpec(d, "subtitle_box", region);
  const withMask = withSpec(withBox, "masks", upsertById(withBox.render_spec.masks, mask));
  return withSpec(withMask, "subtitle_box_mask_id", mask.id);
}
export function removeMask(d: EditorDraft, id: string): EditorDraft {
  return withSpec(
    d,
    "masks",
    d.render_spec.masks.filter((m) => m.id !== id),
  );
}
export function upsertWatermark(d: EditorDraft, w: Watermark): EditorDraft {
  return withSpec(d, "watermarks", upsertById(d.render_spec.watermarks, w));
}
export function removeWatermark(d: EditorDraft, id: string): EditorDraft {
  return withSpec(
    d,
    "watermarks",
    d.render_spec.watermarks.filter((w) => w.id !== id),
  );
}
/** The draft watermarks that came from the library and whose image or font is no longer one of the project's assets (`have`: their artifact ids)
 *  (the cleanup removed the copy): they must be copied again before the draft can be saved. */
export function missingLibraryCopies(spec: DraftRenderSpec, have: ReadonlySet<string>): Watermark[] {
  return spec.watermarks.filter(
    (w) => libraryIdOf(w) !== null && ((w.image_artifact_id && !have.has(w.image_artifact_id)) || (w.font_artifact_id && !have.has(w.font_artifact_id))),
  );
}
/** Restore only the missing artifacts that the watermark still points at. */
export function swapWatermarkArtifacts(
  d: EditorDraft,
  expected: Watermark,
  artifacts: Pick<Watermark, "image_artifact_id" | "font_artifact_id">,
): EditorDraft {
  return withSpec(d, "watermarks", d.render_spec.watermarks.map((w) => {
    if (w.id !== expected.id || libraryIdOf(w) !== libraryIdOf(expected)) return w;
    const image = w.image_artifact_id === expected.image_artifact_id ? artifacts.image_artifact_id ?? w.image_artifact_id : w.image_artifact_id;
    const font = w.font_artifact_id === expected.font_artifact_id ? artifacts.font_artifact_id ?? w.font_artifact_id : w.font_artifact_id;
    return image === w.image_artifact_id && font === w.font_artifact_id ? w : { ...w, image_artifact_id: image, font_artifact_id: font };
  }));
}

export function missingLibrarySubtitleFont(spec: DraftRenderSpec, have: ReadonlySet<string>): LibrarySubtitleFont | undefined {
  const font = spec.library_subtitle_font;
  return font && font.artifact_id === spec.subtitle_style.font_artifact_id && !have.has(font.artifact_id) ? font : undefined;
}

/** A user-selected replacement wins over a library copy that arrives later. */
export function swapSubtitleFontArtifact(d: EditorDraft, expected: LibrarySubtitleFont, fontId: string): EditorDraft {
  const spec = d.render_spec;
  if (spec.subtitle_style.font_artifact_id !== expected.artifact_id
    || spec.library_subtitle_font?.library_id !== expected.library_id
    || spec.library_subtitle_font.artifact_id !== expected.artifact_id) return d;
  return {
    ...d,
    render_spec: {
      ...spec,
      subtitle_style: { ...spec.subtitle_style, font_artifact_id: fontId },
      library_subtitle_font: { ...expected, artifact_id: fontId },
    },
  };
}
/** The shortest part a trim may keep; the engine refuses less. */
export const MIN_TRIM_MS = 500;
/** The kept source time, as the engine clamps it (domain/render.py `trim_window`). */
export function trimWindow(transform: Pick<Transform, "trim_start_ms" | "trim_end_ms">, durationMs: number): { startMs: number; endMs: number } {
  return {
    startMs: Math.min(transform.trim_start_ms, Math.max(0, durationMs - MIN_TRIM_MS)),
    endMs: Math.min(transform.trim_end_ms ?? durationMs, durationMs),
  };
}
export function updateTransform(
  d: EditorDraft,
  patch: Partial<Transform>,
): EditorDraft {
  return withSpec(d, "transform", { ...d.render_spec.transform, ...patch });
}
/** Original-audio and Vietnamese-voice volumes are independent fields of AudioMix. */
export function updateAudio(
  d: EditorDraft,
  patch: Partial<AudioMix>,
): EditorDraft {
  return withSpec(d, "audio", { ...d.render_spec.audio, ...patch });
}
export function setLocalization(
  d: EditorDraft,
  s: LocalizationSettings,
): EditorDraft {
  if (deepEqual(d.localization_settings, s)) return d;
  return {
    ...d,
    localization_settings: s,
    localization_dirty: !deepEqual(s, d.base.localization_settings),
  };
}

/** Which pending parts of a draft belong to it when it moves onto a newer server revision. */
export interface RebaseKeep {
  spec: boolean;
  localization: boolean;
}
/** Copies reference_asset_id/reference_artifact_id/reference_sha256/reference_text from `server.voice` onto `settings.voice`. */
export function withServerReference(
  settings: LocalizationSettings | null,
  server: LocalizationSettings | null,
): LocalizationSettings | null {
  if (!settings || !server) return settings;
  const v = server.voice;
  return {
    ...settings,
    voice: {
      ...settings.voice,
      reference_asset_id: v.reference_asset_id,
      reference_artifact_id: v.reference_artifact_id,
      reference_sha256: v.reference_sha256,
      reference_text: v.reference_text,
    },
  };
}
/** Moves a draft onto `server` (same active extraction, newer revision). Segment commands are kept; render_spec and
 *  localization keep the draft's pending values only where `keep` says this draft owns them, else take the server's. */
export function rebaseDraft(
  d: EditorDraft,
  server: EditorState,
  keep: RebaseKeep,
): EditorDraft {
  const localization_settings = keep.localization
    ? withServerReference(d.localization_settings, server.localization_settings)
    : server.localization_settings;
  return {
    ...d,
    base: server,
    expected_editor_revision: server.editor_revision,
    expected_active_extraction_id: server.active_extraction_id,
    render_spec: keep.spec ? d.render_spec : completeRenderSpec(server.render_spec),
    // Fields set from a library style belong to the spec the draft keeps.
    library_style_fields: keep.spec ? d.library_style_fields : [],
    localization_settings,
    localization_dirty: !deepEqual(localization_settings, server.localization_settings),
  };
}

// --- validation, wire request and persistence ----------------------------------------------------

/** Same keys as the server: `segments[<id or draft id>].<field>`. */
export function validateDraft(d: EditorDraft): Record<string, string[]> {
  const errors: Record<string, string[]> = {};
  const add = (k: string, m: string) => {
    (errors[k] ??= []).push(m);
  };
  // Like the engine: cues of different caption regions may be on screen at the same time, so a cue
  // only has to start after the previous cue of its own region.
  const prevByRegion = new Map<string | null, DraftSegment>();
  for (const s of d.segments) {
    const prev = prevByRegion.get(s.region_id ?? null) ?? null;
    if (!(Number.isInteger(s.start_ms) && s.start_ms >= 0))
      add(`segments[${s.id}].start_ms`, translate("studio.subtitles.validation.startInvalid"));
    if (!Number.isInteger(s.end_ms) || s.end_ms <= s.start_ms)
      add(`segments[${s.id}].end_ms`, translate("studio.subtitles.validation.endBeforeStart"));
    if (prev && s.start_ms < prev.end_ms)
      add(`segments[${s.id}].start_ms`, translate("studio.subtitles.validation.overlap"));
    if (d.base.duration_ms !== null && s.end_ms > d.base.duration_ms)
      add(`segments[${s.id}].end_ms`, translate("studio.subtitles.validation.pastEnd"));
    if (Array.from(s.source_text).length > MAX_TEXT)
      add(`segments[${s.id}].source_text`, translate("studio.subtitles.validation.tooLong", { max: MAX_TEXT }));
    if (Array.from(s.translated_text ?? "").length > MAX_TEXT)
      add(`segments[${s.id}].translated_text`, translate("studio.subtitles.validation.tooLong", { max: MAX_TEXT }));
    prevByRegion.set(s.region_id ?? null, s);
  }
  return errors;
}

export function toSaveRequest(d: EditorDraft): EditorSaveRequest {
  const req: EditorSaveRequest = {
    expected_editor_revision: d.expected_editor_revision,
    expected_active_extraction_id: d.expected_active_extraction_id,
    commands: [...d.commands],
    render_spec: stripSpecUi(d.render_spec),
  };
  if (d.localization_dirty && d.localization_settings)
    req.localization_settings = d.localization_settings;
  if (d.library_style_fields.length) req.library_style_fields = [...d.library_style_fields];
  return req;
}

export function serializeDraft(d: EditorDraft): string {
  return JSON.stringify(d);
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): boolean => typeof v === "string";
const num = (v: unknown): boolean =>
  typeof v === "number" && Number.isFinite(v);
const int = (v: unknown): boolean => num(v) && Number.isInteger(v);
const bool = (v: unknown): boolean => typeof v === "boolean";
const nullable =
  (f: (v: unknown) => boolean) =>
  (v: unknown): boolean =>
    v === null || f(v);
const array =
  (f: (v: unknown) => boolean) =>
  (v: unknown): boolean =>
    Array.isArray(v) && v.every(f);
const oneOf =
  (...values: string[]) =>
  (v: unknown): boolean =>
    typeof v === "string" && values.includes(v);
type Shape = Record<string, (v: unknown) => boolean>;
const shape =
  (s: Shape) =>
  (v: unknown): boolean =>
    isObj(v) && Object.entries(s).every(([k, f]) => f(v[k]));
const translation = oneOf(
  "pending",
  "complete",
  "stale",
  "context_stale",
  "failed",
);
const review = oneOf("untouched", "edited", "needs_review", "approved");
const rect = shape({ x: num, y: num, width: num, height: num });
const segmentFields: Shape = {
  id: str,
  start_ms: int,
  end_ms: int,
  source_text: str,
  translated_text: nullable(str),
  voice_enabled: bool,
  translation_status: translation,
  review_status: review,
};
const voice = shape({
  state: oneOf("ready", "stale", "failed", "missing", "disabled"),
  voice_artifact_id: nullable(str),
  artifact_id: nullable(str),
  duration_ms: nullable(num),
});
const committed = shape({
  ...segmentFields,
  ordinal: int,
  content_hash: str,
  source_confidence: nullable(num),
  voice,
});
const draftSegment = shape({
  ...segmentFields,
  committed: nullable(committed),
});
const textPart = shape({
  draft_id: str,
  source_text: str,
  translated_text: nullable(str),
});
const optionalFields = (v: Record<string, unknown>, fields: Shape) =>
  Object.entries(fields).every(([k, f]) => !(k in v) || f(v[k]));
function validCommand(v: unknown): boolean {
  if (!isObj(v)) return false;
  const fields: Record<string, Shape> = {
    patch: {
      op: oneOf("patch"),
      id: str,
      start_ms: int,
      end_ms: int,
      source_text: str,
      translated_text: nullable(str),
      voice_enabled: bool,
      review_status: review,
    },
    create: {
      op: oneOf("create"),
      draft_id: str,
      start_ms: int,
      end_ms: int,
      source_text: str,
      translated_text: nullable(str),
      voice_enabled: bool,
    },
    delete: { op: oneOf("delete"), id: str },
    split: {
      op: oneOf("split"),
      id: str,
      at_ms: int,
      left: textPart,
      right: textPart,
    },
    merge: {
      op: oneOf("merge"),
      ids: array(str),
      draft_id: str,
      source_text: str,
      translated_text: nullable(str),
    },
  };
  if (typeof v.op !== "string" || !(v.op in fields)) return false;
  const f = fields[v.op];
  if (Object.keys(v).some((k) => !(k in f)) || !optionalFields(v, f))
    return false;
  if (v.op === "patch")
    return str(v.id) && Object.keys(v).some((k) => k !== "op" && k !== "id");
  if (v.op === "create")
    return shape({
      draft_id: str,
      start_ms: int,
      end_ms: int,
      source_text: str,
    })(v);
  return shape(f)(v);
}
const validSpec = shape({
  subtitle_style: shape({
    font_artifact_id: nullable(str),
    font_family: str,
    font_size_px: num,
    primary_color: str,
    outline_color: str,
    outline_px: num,
    shadow_px: num,
    alignment: int,
    margin_left_px: num,
    margin_right_px: num,
    margin_vertical_px: num,
  }),
  masks: array(
    (v) =>
      isObj(v) &&
      shape({ id: str, rect, mode: oneOf("blur", "solid"), enabled: bool })(
        v,
      ) &&
      optionalFields(v, {
        blur_radius: nullable(num),
        fill_rgba: nullable(str),
      }),
  ),
  watermarks: array(
    (v) =>
      isObj(v) &&
      shape({
        id: str,
        rect,
        kind: oneOf("text", "image"),
        opacity: num,
        enabled: bool,
      })(v) &&
      optionalFields(v, {
        text: nullable(str),
        image_artifact_id: nullable(str),
      }),
  ),
  transform: shape({
    crop_preset: oneOf("original", "9:16", "16:9", "1:1", "4:5", "custom"),
    crop_rect: nullable(rect),
    target_width: nullable(num),
    target_height: nullable(num),
    mirror: bool,
    speed: num,
  }),
  audio: shape({
    original_volume: num,
    voice_volume: num,
    music_mode: oneOf("original", "background_only", "background_plus_vocals"),
    vocals_volume: num,
  }),
  output: shape({
    container: oneOf("mp4"),
    video_codec: str,
    audio_codec: str,
    video_bitrate_kbps: nullable(num),
    quality_preset: oneOf("fast", "balanced", "quality"),
  }),
});
const validLocalization = nullable(
  shape({
    voice: shape({ provider: str, model: str, voice_id: str }),
    translation_profile: shape({
      provider: str,
      model: str,
      prompt_revision: int,
      glossary: (v) => isObj(v) && Object.values(v).every(str),
      speaking_rate_sps: num,
    }),
    fitting: shape({
      max_speed: num,
      allow_gap_borrow: bool,
      auto_shorten: bool,
    }),
  }),
);
const outputState = shape({
  state: oneOf("none", "current", "stale"),
  job_id: nullable(str),
  job_state: nullable(str),
  snapshot_id: nullable(str),
  editor_revision: nullable(int),
  artifact_id: nullable(str),
});
const dependencies = shape({
  media: oneOf("ready", "missing"),
  translation_pending: array(str),
  translation_stale: array(str),
  translation_context_stale: array(str),
  translation_failed: array(str),
  voice_missing: array(str),
  voice_stale: array(str),
  voice_failed: array(str),
  needs_review: array(str),
  voice_track: shape({
    state: oneOf("current", "stale", "missing"),
    artifact_id: nullable(str),
  }),
  separation: oneOf("not_needed", "ready", "missing"),
  render: outputState,
  preview_render: outputState,
});
const validState = shape({
  project_id: str,
  source_id: str,
  editor_revision: int,
  active_extraction_id: nullable(str),
  extraction: nullable(shape({ id: str, mode: str, status: str })),
  duration_ms: nullable(num),
  width: nullable(num),
  height: nullable(num),
  frame_rate: nullable(num),
  segments: array(committed),
  render_spec: validSpec,
  render_spec_revision: nullable(int),
  localization_settings: validLocalization,
  dependencies,
  assets: array(
    shape({
      artifact_id: str,
      kind: oneOf("watermark", "font", "music"),
      sha256: str,
      size_bytes: num,
      file_name: str,
      created_at: str,
    }),
  ),
});

/** Only schema_version 1 is accepted; anything malformed yields null (never a partial draft). */
export function migrateDraft(raw: unknown): EditorDraft | null {
  if (!isObj(raw) || raw.schema_version !== EDITOR_DRAFT_SCHEMA_VERSION)
    return null;
  const ok =
    typeof raw.project_id === "string" &&
    typeof raw.source_id === "string" &&
    validState(raw.base) &&
    int(raw.expected_editor_revision) &&
    Number(raw.expected_editor_revision) >= 1 &&
    (raw.expected_active_extraction_id === null ||
      typeof raw.expected_active_extraction_id === "string") &&
    Array.isArray(raw.segments) &&
    raw.segments.every(draftSegment) &&
    Array.isArray(raw.commands) &&
    raw.commands.every(validCommand) &&
    validSpec(raw.render_spec) &&
    validLocalization(raw.localization_settings) &&
    typeof raw.localization_dirty === "boolean" &&
    Number.isInteger(raw.next_draft_seq) &&
    Number(raw.next_draft_seq) >= 1;
  if (!ok) return null;
  const draft = raw as unknown as EditorDraft;
  // A draft stored before the set existed has none.
  const applied = Array.isArray(raw.library_style_fields) && raw.library_style_fields.every((f) => typeof f === "string");
  const renderSpec = completeRenderSpec(draft.render_spec);
  const font = renderSpec.library_subtitle_font;
  if (!font || !str(font.library_id) || !str(font.artifact_id) || font.artifact_id !== renderSpec.subtitle_style.font_artifact_id) {
    delete renderSpec.library_subtitle_font;
  }
  return {
    ...draft,
    render_spec: renderSpec,
    library_style_fields: applied ? (raw.library_style_fields as string[]) : [],
  };
}

export function remapId(id: string, idMap: Record<string, string>): string {
  return idMap[id] ?? id;
}
