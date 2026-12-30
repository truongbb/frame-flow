import { isValidNormRect } from "@/lib/geometry";
import type { NormalizedRect, PresetValue, RenderSpecValue, Watermark, WatermarkLibraryItem, WatermarkSlot } from "@/lib/api/types";
import { translate } from "@/i18n";

/** The form edits a deep copy of PresetValue; there is no lossy view model. */
export type PresetForm = PresetValue;

/** Mirrors M1 `default_render_spec_value()`. */
export const DEFAULT_RENDER_SPEC: Required<RenderSpecValue> = {
  subtitle_style: { font_artifact_id: null, font_family: "Noto Sans", font_size_px: 48, font_weight: 400, primary_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 3.0, background_direction: "horizontal", background_shape: "square", background_radius_px: 12, shadow_px: 0.0, alignment: 2, margin_left_px: 40, margin_right_px: 40, margin_vertical_px: 60 },
  masks: [],
  watermarks: [],
  transform: { crop_preset: "original", crop_rect: null, target_width: null, target_height: null, mirror: false, speed: 1.0, zoom: 1.0, trim_start_ms: 0, trim_end_ms: null },
  audio: { original_volume: 1.0, voice_volume: 1.0, music_mode: "original", vocals_volume: 0.15, music_artifact_id: null, music_name: null, music_volume: 0.3 },
  output: { container: "mp4", video_codec: "h264", audio_codec: "aac", video_bitrate_kbps: null, quality_preset: "balanced" },
  subtitle_box: null,
  subtitle_box_mask_id: null,
  subtitle_cover: "main",
  subtitle_regions: [],
  user_style_fields: [],
  subtitle_box_user_set: false,
};

const newSlotId = () => crypto.randomUUID();

/** A legacy inline watermark as one slot: `slot_id` is the watermark's id, as the engine's `effective_watermark_slots` does it. */
export function inlineSlot(w: Watermark): WatermarkSlot {
  return { slot_id: w.id, source: "inline", inline: w, library_id: null, enabled: true };
}
/** The preset's ordered slots. A preset with no slots (`null`: a legacy one) gets one inline slot per watermark. */
export function effectiveSlots(v: PresetValue): WatermarkSlot[] {
  return v.watermark_slots ?? (v.render_spec_defaults?.watermarks ?? []).map(inlineSlot);
}
/** `ids` as new library slots after `slots`; one item may be added more than once, each slot has its own id. */
export function libraryAdded(slots: WatermarkSlot[], ids: string[]): WatermarkSlot[] {
  return [...slots, ...ids.map((library_id): WatermarkSlot => ({ slot_id: newSlotId(), source: "library", inline: null, library_id, enabled: true }))];
}
/** `slots` with the slot at `from` moved to `to`; the same array when `to` is off the ends. */
export function moveSlot(slots: WatermarkSlot[], from: number, to: number): WatermarkSlot[] {
  if (to < 0 || to >= slots.length || from < 0 || from >= slots.length || from === to) return slots;
  const next = [...slots];
  const [slot] = next.splice(from, 1);
  next.splice(to, 0, slot);
  return next;
}
/** Whether the slot draws: an inline one needs the slot and its watermark on (engine decision 8); a library one needs the slot. */
export function slotEnabled(slot: WatermarkSlot): boolean {
  return slot.source === "inline" ? slot.enabled && (slot.inline?.enabled ?? true) : slot.enabled;
}
const UNRESOLVED_RECT: NormalizedRect = { x: 0, y: 0, width: 0, height: 0 };
/** A library item as the watermark a slot draws. An anchor item keeps its placement and has no rect until `resolveWatermarkRect` has
 *  the image size or text metrics; a free item is just its rect. */
export function libraryWatermark(item: WatermarkLibraryItem, id: string, enabled: boolean): Watermark {
  return {
    id, kind: item.kind, text: item.text, image_artifact_id: null, font_artifact_id: null, font_size_px: item.font_size_px, font_color: item.font_color,
    outline_color: item.outline_color, outline_px: item.outline_px, opacity: item.opacity, enabled,
    placement: item.placement.mode === "anchor" ? item.placement : null,
    rect: item.placement.mode === "free" ? item.placement.rect : UNRESOLVED_RECT,
  };
}

export function newPresetValue(): PresetValue {
  return {
    name: "",
    extraction_defaults: { mode: "ocr", region: null, sample_fps: 2.0, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: null },
    fitting: { max_speed: 1.2, allow_gap_borrow: true, auto_shorten: true },
    separation: "off",
    auto_run_until: "preview_rendered",
    render_spec_defaults: structuredClone(DEFAULT_RENDER_SPEC),
    voice: { provider: "f5", model: "default", voice_id: "default" },
    translation_profile: { provider: "ollama", model: "default", prompt_revision: 1, glossary: {}, speaking_rate_sps: 4.5 },
    watermark_slots: [],
    subtitle_style_id: null,
  };
}

type Full = Required<Pick<PresetValue, "extraction_defaults" | "fitting" | "render_spec_defaults" | "voice" | "translation_profile">> & PresetValue & { watermark_slots: WatermarkSlot[] };
/** Fills sections the server omitted with canonical defaults (the server normally returns every section). */
export function completePresetValue(v: PresetValue): Full {
  const d = newPresetValue();
  const spec = { ...structuredClone(DEFAULT_RENDER_SPEC), ...(v.render_spec_defaults ?? {}) };
  spec.transform = { ...DEFAULT_RENDER_SPEC.transform, ...spec.transform };
  spec.audio = { ...DEFAULT_RENDER_SPEC.audio, ...spec.audio };
  // The form holds the watermarks as slots only; saving sends them as `watermark_slots` and an empty inline list (engine decision 2).
  const watermark_slots = structuredClone(effectiveSlots(v));
  spec.watermarks = [];
  return {
    name: v.name, separation: v.separation, auto_run_until: v.auto_run_until,
    extraction_defaults: v.extraction_defaults ?? d.extraction_defaults!,
    fitting: v.fitting ?? d.fitting!,
    render_spec_defaults: spec,
    voice: v.voice ?? d.voice!,
    translation_profile: v.translation_profile ?? d.translation_profile!,
    watermark_slots,
    subtitle_style_id: v.subtitle_style_id ?? null,
  };
}
/** Extracts the PresetValue fields from a Preset (drops id/revision/timestamps). */
export function valueOf(p: PresetValue & { id?: string }): Full {
  return completePresetValue({ name: p.name, extraction_defaults: p.extraction_defaults, fitting: p.fitting, render_spec_defaults: p.render_spec_defaults,
    voice: p.voice, translation_profile: p.translation_profile, separation: p.separation, auto_run_until: p.auto_run_until,
    watermark_slots: p.watermark_slots, subtitle_style_id: p.subtitle_style_id });
}

/** Immutable deep set along a dotted path (numeric segments index arrays). */
export function setIn<T>(v: T, path: string, value: unknown): T {
  const [head, ...rest] = path.split(".");
  const container = (Array.isArray(v) ? [...v] : { ...(v as object) }) as Record<string, unknown>;
  const current = container[head];
  container[head] = rest.length === 0 ? value : setIn(current ?? (/^\d+$/.test(rest[0]) ? [] : {}), rest.join("."), value);
  if (Array.isArray(v)) return container as unknown as T;
  if (rest.length === 0 && Object.is(current, value)) return v;
  return container as T;
}

const add = (e: Record<string, string[]>, k: string, m: string) => { (e[k] ??= []).push(m); };
export function validatePresetValue(v: PresetValue): Record<string, string[]> {
  const e: Record<string, string[]> = {};
  const name = v.name?.trim() ?? "";
  if (name.length < 1 || name.length > 200) add(e, "name", translate("presets.validation.name"));
  const x = v.extraction_defaults;
  if (x) {
    if (!(x.sample_fps >= 0.5 && x.sample_fps <= 5)) add(e, "extraction_defaults.sample_fps", translate("presets.validation.sampleFps"));
    if (!Number.isInteger(x.ocr_merge_gap_ms) || x.ocr_merge_gap_ms < 0) add(e, "extraction_defaults.ocr_merge_gap_ms", translate("presets.validation.ocrMergeGap"));
    // Plan B: the region is optional; each video's own setup draws its subtitle box on its frames.
    if (x.region && !isValidNormRect(x.region)) add(e, "extraction_defaults.region", translate("presets.validation.region"));
  }
  const f = v.fitting;
  if (f && !(f.max_speed >= 1 && f.max_speed <= 1.5)) add(e, "fitting.max_speed", translate("presets.validation.maxSpeed"));
  const glossary = v.translation_profile?.glossary ?? {};
  const seen = new Set<string>();
  for (const [k, val] of Object.entries(glossary)) {
    const key = k.trim();
    if (!key) add(e, "translation_profile.glossary", translate("presets.validation.glossaryEmpty"));
    else if (seen.has(key)) add(e, "translation_profile.glossary", translate("presets.validation.glossaryDuplicate", { term: key }));
    seen.add(key);
    if (!val.trim()) add(e, "translation_profile.glossary", key ? translate("presets.validation.glossaryValue", { term: key }) : translate("presets.validation.glossaryValueEmptyTerm"));
  }
  const spec = v.render_spec_defaults;
  (spec?.masks ?? []).forEach((m, i) => { if (!isValidNormRect(m.rect)) add(e, `render_spec_defaults.masks.${i}.rect`, translate("presets.validation.maskRect")); });
  (spec?.watermarks ?? []).forEach((w, i) => {
    if (!isValidNormRect(w.rect)) add(e, `render_spec_defaults.watermarks.${i}.rect`, translate("presets.validation.watermarkRect"));
    if (w.kind === "image" && !w.image_artifact_id) add(e, `render_spec_defaults.watermarks.${i}.image_artifact_id`, translate("presets.validation.watermarkImage"));
    if (w.kind === "text" && !w.text?.trim()) add(e, `render_spec_defaults.watermarks.${i}.text`, translate("presets.validation.watermarkText"));
    if (!(w.opacity >= 0 && w.opacity <= 1)) add(e, `render_spec_defaults.watermarks.${i}.opacity`, translate("presets.validation.opacity"));
  });
  (v.watermark_slots ?? []).forEach((slot, i) => {
    const w = slot.inline;
    if (slot.source !== "inline" || !w) return;
    const at = `watermark_slots.${i}.inline`;
    if (!isValidNormRect(w.rect)) add(e, `${at}.rect`, translate("presets.validation.watermarkRect"));
    if (w.kind === "image" && !w.image_artifact_id) add(e, `${at}.image_artifact_id`, translate("presets.validation.watermarkImage"));
    if (w.kind === "text" && !w.text?.trim()) add(e, `${at}.text`, translate("presets.validation.watermarkText"));
    if (!(w.opacity >= 0 && w.opacity <= 1)) add(e, `${at}.opacity`, translate("presets.validation.opacity"));
  });
  const audio = spec?.audio;
  if (audio) {
    if (!(audio.original_volume >= 0 && audio.original_volume <= 2)) add(e, "render_spec_defaults.audio.original_volume", translate("presets.validation.volume"));
    if (!(audio.voice_volume >= 0 && audio.voice_volume <= 2)) add(e, "render_spec_defaults.audio.voice_volume", translate("presets.validation.volume"));
  }
  return e;
}

export const WATERMARK_TYPES = ["image/png", "image/jpeg", "image/webp"];
export const MAX_WATERMARK_BYTES = 20 * 1024 * 1024;
/** Early client feedback only; the server stays authoritative. */
export function validateAssetFile(kind: "watermark" | "font", f: File): string | null {
  if (kind === "watermark") {
    if (!WATERMARK_TYPES.includes(f.type)) return translate("presets.validation.imageType");
    if (f.size > MAX_WATERMARK_BYTES) return translate("presets.validation.imageSize");
    return null;
  }
  return /\.(ttf|otf|ttc)$/i.test(f.name) ? null : translate("presets.validation.fontType");
}
/** Strips "body." and "body.value." prefixes so server keys match form paths. */
export function serverFieldErrors(fe: Record<string, string[]>): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const [k, v] of Object.entries(fe)) {
    const key = k.replace(/^body\.value\./, "").replace(/^body\./, "");
    out[key] = [...(out[key] ?? []), ...v];
  }
  return out;
}
