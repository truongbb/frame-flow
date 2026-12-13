// EditorDraft v1: committed base + command log + RenderSpec (M7 Task 7, canonical Task 10 part 1).
// Every function is pure: it returns a new object, never mutates its input, and shares unchanged branches.
import type {
  AudioMix, EditorSaveRequest, EditorSegment, EditorState, LocalizationSettings, Mask, PatchCommand,
  RenderSpecValue, ReviewStatus, SubtitleStyle, Transform, TranslationStatus, Watermark,
} from "@/lib/api/types";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";

export const EDITOR_DRAFT_SCHEMA_VERSION = 1 as const;
export type SegmentCommand = NonNullable<EditorSaveRequest["commands"]>[number];
/** RenderSpecValue with every section present (the server always returns full sections). */
export type DraftRenderSpec = Required<RenderSpecValue>;

export interface DraftSegment {
  id: string; // durable UUID or "draft:<n>"
  start_ms: number; end_ms: number; source_text: string; translated_text: string | null; voice_enabled: boolean;
  translation_status: TranslationStatus; review_status: ReviewStatus;
  committed: EditorSegment | null; // base row when the id is durable
}
export interface EditorDraft {
  schema_version: 1; project_id: string; source_id: string;
  base: EditorState;
  expected_editor_revision: number; expected_active_extraction_id: string | null;
  segments: readonly DraftSegment[]; // sorted by start_ms
  commands: readonly SegmentCommand[];
  render_spec: DraftRenderSpec;
  localization_settings: LocalizationSettings | null; localization_dirty: boolean;
  next_draft_seq: number;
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

export type SegmentPatch = Partial<Pick<DraftSegment, "start_ms" | "end_ms" | "source_text" | "translated_text" | "voice_enabled" | "review_status">>;
type TextPart = { source_text: string; translated_text: string | null };

const MAX_TEXT = 2000;

export function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => deepEqual(v, b[i]));
  const ra = a as Record<string, unknown>; const rb = b as Record<string, unknown>;
  const ka = Object.keys(ra).filter((k) => ra[k] !== undefined); const kb = Object.keys(rb).filter((k) => rb[k] !== undefined);
  return ka.length === kb.length && ka.every((k) => deepEqual(ra[k], rb[k]));
}

function completeRenderSpec(spec: RenderSpecValue): DraftRenderSpec {
  return {
    subtitle_style: spec.subtitle_style ?? structuredClone(DEFAULT_RENDER_SPEC.subtitle_style),
    masks: spec.masks ?? [],
    watermarks: spec.watermarks ?? [],
    transform: spec.transform ?? structuredClone(DEFAULT_RENDER_SPEC.transform),
    audio: spec.audio ?? structuredClone(DEFAULT_RENDER_SPEC.audio),
    output: spec.output ?? structuredClone(DEFAULT_RENDER_SPEC.output),
  };
}

const statusFor = (translated: string | null): TranslationStatus => (translated === null ? "pending" : "complete");
const byStart = (a: DraftSegment, b: DraftSegment) => a.start_ms - b.start_ms || a.end_ms - b.end_ms;

function fromCommitted(s: EditorSegment): DraftSegment {
  return {
    id: s.id, start_ms: s.start_ms, end_ms: s.end_ms, source_text: s.source_text, translated_text: s.translated_text,
    voice_enabled: s.voice_enabled, translation_status: s.translation_status, review_status: s.review_status, committed: s,
  };
}

export function draftFromState(state: EditorState): EditorDraft {
  return {
    schema_version: EDITOR_DRAFT_SCHEMA_VERSION, project_id: state.project_id, source_id: state.source_id, base: state,
    expected_editor_revision: state.editor_revision, expected_active_extraction_id: state.active_extraction_id,
    segments: [...state.segments].map(fromCommitted).sort(byStart), commands: [],
    render_spec: completeRenderSpec(state.render_spec),
    localization_settings: state.localization_settings, localization_dirty: false, next_draft_seq: 1,
  };
}

export function isDirty(d: EditorDraft): boolean {
  return d.commands.length > 0 || d.localization_dirty || !deepEqual(d.render_spec, completeRenderSpec(d.base.render_spec));
}

function findSegment(d: EditorDraft, id: string, field = "id"): DraftSegment {
  const s = d.segments.find((x) => x.id === id);
  if (!s) throw new DraftError(field, `unknown segment ${id}`);
  return s;
}
const withSegments = (d: EditorDraft, segments: DraftSegment[], command: SegmentCommand, extra: Partial<EditorDraft> = {}): EditorDraft =>
  ({ ...d, ...extra, segments: segments.sort(byStart), commands: [...d.commands, command] });

// --- segment operations ---------------------------------------------------------------------

const TEXT_ONLY: ReadonlyArray<ReadonlyArray<keyof SegmentPatch>> = [["source_text"], ["translated_text"]];
const TIMING: ReadonlySet<keyof SegmentPatch> = new Set(["start_ms", "end_ms"]);

/** Coalescing only for identical field sets of one text field, or purely timing fields. */
function coalescible(keys: (keyof SegmentPatch)[]): boolean {
  if (TEXT_ONLY.some((t) => t.length === keys.length && t[0] === keys[0])) return true;
  return keys.length > 0 && keys.every((k) => TIMING.has(k));
}
const patchKeys = (c: PatchCommand) => (Object.keys(c) as (keyof PatchCommand)[]).filter((k) => k !== "op" && k !== "id").sort() as (keyof SegmentPatch)[];

/** Applies the server's Task 2 status rules so the UI shows the predicted status before save. */
function applyPatch(s: DraftSegment, patch: SegmentPatch): DraftSegment {
  const next: DraftSegment = { ...s, ...patch };
  const edited = ["start_ms", "end_ms", "source_text", "translated_text"].some((k) => k in patch);
  if ("source_text" in patch && !("translated_text" in patch)) next.translation_status = "stale";
  if ("translated_text" in patch) next.translation_status = statusFor(patch.translated_text ?? null);
  if (!("review_status" in patch) && edited) next.review_status = "edited";
  return next;
}

export function patchSegment(d: EditorDraft, id: string, patch: SegmentPatch): EditorDraft {
  const s = findSegment(d, id);
  const changed: SegmentPatch = {};
  for (const [k, v] of Object.entries(patch) as [keyof SegmentPatch, unknown][]) {
    if (v === undefined || s[k] === v) continue;
    (changed as Record<string, unknown>)[k] = v;
  }
  const keys = (Object.keys(changed) as (keyof SegmentPatch)[]).sort();
  if (keys.length === 0) return d;
  const segments = d.segments.map((x) => (x.id === id ? applyPatch(x, changed) : x));
  const last = d.commands.at(-1);
  if (last && last.op === "patch" && last.id === id && coalescible(keys) && deepEqual(patchKeys(last), keys)) {
    return { ...d, segments, commands: [...d.commands.slice(0, -1), { ...last, ...changed }] };
  }
  return { ...d, segments, commands: [...d.commands, { op: "patch", id, ...changed }] };
}

function nextId(d: EditorDraft, offset = 0): string { return `draft:${d.next_draft_seq + offset}`; }
function newSegment(id: string, start_ms: number, end_ms: number, part: TextPart, voice_enabled: boolean): DraftSegment {
  return { id, start_ms, end_ms, source_text: part.source_text, translated_text: part.translated_text, voice_enabled,
    translation_status: statusFor(part.translated_text), review_status: "edited", committed: null };
}

export function createSegment(d: EditorDraft, input: { start_ms: number; end_ms: number; source_text: string; translated_text?: string | null }): { draft: EditorDraft; id: string } {
  const id = nextId(d);
  const translated_text = input.translated_text ?? null;
  const seg = newSegment(id, input.start_ms, input.end_ms, { source_text: input.source_text, translated_text }, true);
  const command: SegmentCommand = { op: "create", draft_id: id, start_ms: input.start_ms, end_ms: input.end_ms, source_text: input.source_text, translated_text, voice_enabled: true };
  return { draft: withSegments(d, [...d.segments, seg], command, { next_draft_seq: d.next_draft_seq + 1 }), id };
}

export function splitSegment(d: EditorDraft, id: string, at_ms: number, left: TextPart, right: TextPart): { draft: EditorDraft; leftId: string; rightId: string } {
  const s = findSegment(d, id);
  if (!(s.start_ms < at_ms && at_ms < s.end_ms)) throw new DraftError("at_ms", "split time must be strictly inside the segment");
  const leftId = nextId(d); const rightId = nextId(d, 1);
  const segments = d.segments.filter((x) => x.id !== id);
  segments.push(newSegment(leftId, s.start_ms, at_ms, left, s.voice_enabled), newSegment(rightId, at_ms, s.end_ms, right, s.voice_enabled));
  const command: SegmentCommand = { op: "split", id, at_ms,
    left: { draft_id: leftId, source_text: left.source_text, translated_text: left.translated_text },
    right: { draft_id: rightId, source_text: right.source_text, translated_text: right.translated_text } };
  return { draft: withSegments(d, segments, command, { next_draft_seq: d.next_draft_seq + 2 }), leftId, rightId };
}

export function mergeSegments(d: EditorDraft, ids: readonly string[]): { draft: EditorDraft; id: string } {
  if (ids.length < 2 || new Set(ids).size !== ids.length) throw new DraftError("ids", "merge needs at least two distinct segments");
  const positions = ids.map((x) => d.segments.findIndex((s) => s.id === x));
  if (positions.some((p) => p < 0)) throw new DraftError("ids", "unknown segment");
  if (!positions.every((p, i) => p === positions[0] + i)) throw new DraftError("ids", "merge needs adjacent segments in ascending order");
  const parents = positions.map((p) => d.segments[p]);
  const translated = parents.map((s) => s.translated_text).filter((t): t is string => t !== null);
  const part: TextPart = { source_text: parents.map((s) => s.source_text).join(""), translated_text: translated.length ? translated.join(" ") : null };
  const id = nextId(d);
  const merged = newSegment(id, parents[0].start_ms, parents[parents.length - 1].end_ms, part, parents.some((s) => s.voice_enabled));
  const segments = [...d.segments.filter((s) => !ids.includes(s.id)), merged];
  const command: SegmentCommand = { op: "merge", ids: [...ids], draft_id: id, source_text: part.source_text, translated_text: part.translated_text };
  return { draft: withSegments(d, segments, command, { next_draft_seq: d.next_draft_seq + 1 }), id };
}

export function deleteSegment(d: EditorDraft, id: string): EditorDraft {
  findSegment(d, id);
  return withSegments(d, d.segments.filter((s) => s.id !== id), { op: "delete", id });
}

/** Splits at the whitespace nearest to fraction*length, else at the character index round(fraction*length). */
export function proposeSplitText(text: string, fraction: number): [string, string] {
  const chars = Array.from(text);
  const target = Math.round(Math.min(1, Math.max(0, fraction)) * chars.length);
  const window = 0.2 * chars.length;
  let best = -1;
  chars.forEach((c, i) => {
    if (/\s/.test(c) && Math.abs(i - target) <= window && (best < 0 || Math.abs(i - target) < Math.abs(best - target))) best = i;
  });
  if (best >= 0) return [chars.slice(0, best).join("").trimEnd(), chars.slice(best + 1).join("").trimStart()];
  return [chars.slice(0, target).join(""), chars.slice(target).join("")];
}

export function insertLineBreak(text: string, caret: number): string {
  const at = Math.min(text.length, Math.max(0, caret));
  return `${text.slice(0, at)}\n${text.slice(at)}`;
}

// --- render spec and localization -------------------------------------------------------------

function withSpec<K extends keyof DraftRenderSpec>(d: EditorDraft, key: K, value: DraftRenderSpec[K]): EditorDraft {
  if (deepEqual(d.render_spec[key], value)) return d;
  return { ...d, render_spec: { ...d.render_spec, [key]: value } };
}
export function updateSubtitleStyle(d: EditorDraft, patch: Partial<SubtitleStyle>): EditorDraft {
  return withSpec(d, "subtitle_style", { ...d.render_spec.subtitle_style, ...patch });
}
function upsertById<T extends { id: string }>(list: readonly T[], item: T): T[] {
  return list.some((x) => x.id === item.id) ? list.map((x) => (x.id === item.id ? item : x)) : [...list, item];
}
export function upsertMask(d: EditorDraft, mask: Mask): EditorDraft { return withSpec(d, "masks", upsertById(d.render_spec.masks, mask)); }
export function removeMask(d: EditorDraft, id: string): EditorDraft { return withSpec(d, "masks", d.render_spec.masks.filter((m) => m.id !== id)); }
export function upsertWatermark(d: EditorDraft, w: Watermark): EditorDraft { return withSpec(d, "watermarks", upsertById(d.render_spec.watermarks, w)); }
export function removeWatermark(d: EditorDraft, id: string): EditorDraft { return withSpec(d, "watermarks", d.render_spec.watermarks.filter((w) => w.id !== id)); }
export function updateTransform(d: EditorDraft, patch: Partial<Transform>): EditorDraft {
  return withSpec(d, "transform", { ...d.render_spec.transform, ...patch });
}
/** Original-audio and Vietnamese-voice volumes are independent fields of AudioMix. */
export function updateAudio(d: EditorDraft, patch: Partial<AudioMix>): EditorDraft {
  return withSpec(d, "audio", { ...d.render_spec.audio, ...patch });
}
export function setLocalization(d: EditorDraft, s: LocalizationSettings): EditorDraft {
  if (deepEqual(d.localization_settings, s)) return d;
  return { ...d, localization_settings: s, localization_dirty: !deepEqual(s, d.base.localization_settings) };
}

// --- validation, wire request and persistence ----------------------------------------------------

/** Same keys as the server: `segments[<id or draft id>].<field>`. */
export function validateDraft(d: EditorDraft): Record<string, string[]> {
  const errors: Record<string, string[]> = {};
  const add = (k: string, m: string) => { (errors[k] ??= []).push(m); };
  let prev: DraftSegment | null = null;
  for (const s of d.segments) {
    if (!(Number.isInteger(s.start_ms) && s.start_ms >= 0)) add(`segments[${s.id}].start_ms`, "Must be a non-negative integer");
    if (!Number.isInteger(s.end_ms) || s.end_ms <= s.start_ms) add(`segments[${s.id}].end_ms`, "End must be after start");
    if (prev && s.start_ms < prev.end_ms) add(`segments[${s.id}].start_ms`, "Segments overlap");
    if (d.base.duration_ms !== null && s.end_ms > d.base.duration_ms) add(`segments[${s.id}].end_ms`, "Exceeds source duration");
    if (s.source_text.length > MAX_TEXT) add(`segments[${s.id}].source_text`, "Too long");
    if ((s.translated_text ?? "").length > MAX_TEXT) add(`segments[${s.id}].translated_text`, "Too long");
    prev = s;
  }
  return errors;
}

export function toSaveRequest(d: EditorDraft): EditorSaveRequest {
  const req: EditorSaveRequest = {
    expected_editor_revision: d.expected_editor_revision, expected_active_extraction_id: d.expected_active_extraction_id,
    commands: [...d.commands], render_spec: d.render_spec,
  };
  if (d.localization_dirty && d.localization_settings) req.localization_settings = d.localization_settings;
  return req;
}

export function serializeDraft(d: EditorDraft): string { return JSON.stringify(d); }

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** Only schema_version 1 is accepted; anything malformed yields null (never a partial draft). */
export function migrateDraft(raw: unknown): EditorDraft | null {
  if (!isObj(raw) || raw.schema_version !== EDITOR_DRAFT_SCHEMA_VERSION) return null;
  const ok =
    typeof raw.project_id === "string" && typeof raw.source_id === "string" && isObj(raw.base) &&
    typeof raw.expected_editor_revision === "number" &&
    (raw.expected_active_extraction_id === null || typeof raw.expected_active_extraction_id === "string") &&
    Array.isArray(raw.segments) && raw.segments.every(isObj) && Array.isArray(raw.commands) && raw.commands.every(isObj) &&
    isObj(raw.render_spec) && ["subtitle_style", "masks", "watermarks", "transform", "audio", "output"].every((k) => k in (raw.render_spec as object)) &&
    (raw.localization_settings === null || isObj(raw.localization_settings)) &&
    typeof raw.localization_dirty === "boolean" && Number.isInteger(raw.next_draft_seq);
  return ok ? (raw as unknown as EditorDraft) : null;
}

export function remapId(id: string, idMap: Record<string, string>): string { return idMap[id] ?? id; }
