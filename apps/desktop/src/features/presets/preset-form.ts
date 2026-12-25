import { isValidNormRect } from "@/lib/geometry";
import type { PresetValue, RenderSpecValue } from "@/lib/api/types";
import { translate } from "@/i18n";

/** The form edits a deep copy of PresetValue; there is no lossy view model. */
export type PresetForm = PresetValue;

/** Mirrors M1 `default_render_spec_value()`. */
export const DEFAULT_RENDER_SPEC: Required<RenderSpecValue> = {
  subtitle_style: { font_artifact_id: null, font_family: "Noto Sans", font_size_px: 48, primary_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 3.0, background_direction: "horizontal", shadow_px: 0.0, alignment: 2, margin_left_px: 40, margin_right_px: 40, margin_vertical_px: 60 },
  masks: [],
  watermarks: [],
  transform: { crop_preset: "original", crop_rect: null, target_width: null, target_height: null, mirror: false, speed: 1.0 },
  audio: { original_volume: 1.0, voice_volume: 1.0, music_mode: "original", vocals_volume: 0.15 },
  output: { container: "mp4", video_codec: "h264", audio_codec: "aac", video_bitrate_kbps: null, quality_preset: "balanced" },
  subtitle_box: null,
  subtitle_box_mask_id: null,
  subtitle_cover: "main",
};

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
  };
}

type Full = Required<Pick<PresetValue, "extraction_defaults" | "fitting" | "render_spec_defaults" | "voice" | "translation_profile">> & PresetValue;
/** Fills sections the server omitted with canonical defaults (the server normally returns every section). */
export function completePresetValue(v: PresetValue): Full {
  const d = newPresetValue();
  const spec = { ...structuredClone(DEFAULT_RENDER_SPEC), ...(v.render_spec_defaults ?? {}) };
  return {
    name: v.name, separation: v.separation, auto_run_until: v.auto_run_until,
    extraction_defaults: v.extraction_defaults ?? d.extraction_defaults!,
    fitting: v.fitting ?? d.fitting!,
    render_spec_defaults: spec,
    voice: v.voice ?? d.voice!,
    translation_profile: v.translation_profile ?? d.translation_profile!,
  };
}
/** Extracts the PresetValue fields from a Preset (drops id/revision/timestamps). */
export function valueOf(p: PresetValue & { id?: string }): Full {
  return completePresetValue({ name: p.name, extraction_defaults: p.extraction_defaults, fitting: p.fitting, render_spec_defaults: p.render_spec_defaults,
    voice: p.voice, translation_profile: p.translation_profile, separation: p.separation, auto_run_until: p.auto_run_until });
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

/** Reference voice the user has picked but not yet uploaded (kept across a failed upload so they can retry). */
export interface ReferenceDraft { file: File | null; transcript: string; error: string | null }
export const EMPTY_REFERENCE_DRAFT: ReferenceDraft = { file: null, transcript: "", error: null };
export const MAX_REFERENCE_TRANSCRIPT = 500;
/** Client-side checks before upload; the engine still validates 3–15 s and the transcript. */
export function referenceDraftProblem(d: ReferenceDraft): string | null {
  const text = d.transcript.trim();
  if (!text || text.length > MAX_REFERENCE_TRANSCRIPT) return translate("presets.validation.transcript", { max: MAX_REFERENCE_TRANSCRIPT });
  if (!d.file) return translate("presets.validation.referenceFile");
  return null;
}
// FileReader rather than Blob.arrayBuffer(): available in every WebView and in the test DOM.
function readBytes(f: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error ?? new Error("read failed"));
    reader.readAsArrayBuffer(f);
  });
}
/** Reads a UTF-8 .txt transcript and keeps the first 500 characters for the reference field. */
export async function readTranscriptFile(f: File): Promise<{ text: string } | { error: string }> {
  if (!/\.txt$/i.test(f.name) && f.type !== "text/plain") return { error: translate("presets.validation.txtType") };
  let raw: string;
  try { raw = new TextDecoder("utf-8", { fatal: true }).decode(await readBytes(f)); }
  catch { return { error: translate("presets.validation.txtEncoding") }; }
  const text = raw.replace(/^\uFEFF/, "").trim();
  if (!text) return { error: translate("presets.validation.txtEmpty") };
  return { text: text.slice(0, MAX_REFERENCE_TRANSCRIPT) };
}
