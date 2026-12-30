// What the studio's preset chip says: which parts of a video still match the preset it was set up from. Pure: the
// chip component reads the stores and the library, then asks these functions. Spec §6.3.
import type { ExtractionMode, LocalizationSettings, ModelState, Preset, SubtitleStyleLibraryItem } from "@/lib/api/types";
import { completeRenderSpec, deepEqual, type DraftRenderSpec } from "@/features/editor/model";
import { needsAsr, needsOcr, type ExtractionFormValue } from "@/features/sources/extraction-form";
import { NO_ADDED_MUSIC } from "@/features/sources/video-setup-model";
import type { StudioPanel } from "@/app/paths";

export type PresetGroup = "style" | "extraction" | "voice" | "fitting" | "audio";
/** Not counted as differences: `presetHasNoVoice` (the preset picks no voice, so there is nothing to compare) and `unknown`
 *  (the voice library could not be read). */
export type GroupStatus = "same" | "differs" | "presetHasNoVoice" | "unknown";
export interface GroupResult { status: GroupStatus; reason?: "modelNotInstalled" }
export type PresetGroups = Record<PresetGroup, GroupResult>;

/** The popover's rows, in order, and the panel each one opens. */
export const PRESET_GROUPS: readonly PresetGroup[] = ["style", "extraction", "voice", "fitting", "audio"];
export const GROUP_PANEL: Record<PresetGroup, StudioPanel> = {
  style: "text", extraction: "subtitles", voice: "audio", fitting: "audio", audio: "audio",
};

export interface PresetGroupsInput {
  preset: Preset;
  /** The video's current draft spec. */
  spec: DraftRenderSpec;
  localization: LocalizationSettings | null;
  /** The extraction form as drafted (the mode and models the video would run with). */
  extraction: ExtractionFormValue;
  /** `sha256` of the video's saved reference voice. */
  voiceSha256: string | null;
  /** A clip waits for Save (a picked file or an applied preset's voice). */
  hasPendingReference: boolean;
  /** The library voice that waiting clip was copied from; null for a file from outside the library. */
  pendingLibraryVoiceId: string | null;
  /** `sha256` of the library voice the preset points to; null when the library has no such voice, undefined when it could not be read. */
  presetVoiceSha256: string | null | undefined;
  models: ModelState[];
  /** The library style the preset points to (`subtitle_style_id`), which wins over the style stored in the preset for every presentation
   *  field. Null: the preset points to one but it could not be read, so the style row is `unknown`. Left out: the old comparison, with the
   *  style stored in the preset. A preset without `subtitle_style_id` ignores it. */
  libraryStyle?: SubtitleStyleLibraryItem | null;
}

const defaultModel = (models: ModelState[], area: "ocr" | "asr") => models.find((m) => m.area === area && m.default)?.model_id ?? null;
/** A null model id means the area's default model, as the extraction form fills it in. */
export const resolvedModel = (id: string | null | undefined, models: ModelState[], area: "ocr" | "asr") => id ?? defaultModel(models, area);
/** Whether this machine has the model, for that area. */
export const isInstalled = (id: string | null, models: ModelState[], area: "ocr" | "asr") =>
  id !== null && models.some((m) => m.model_id === id && m.area === area && m.status === "installed");

/** The preset's models that the video cannot take because they are not installed, one per area at most; empty when it can take all. */
export function missingPresetModels(preset: Preset, models: ModelState[]): { area: "ocr" | "asr"; model_id: string }[] {
  const d = preset.extraction_defaults;
  if (!d) return [];
  const out: { area: "ocr" | "asr"; model_id: string }[] = [];
  const check = (area: "ocr" | "asr", id: string | null | undefined) => {
    const model_id = resolvedModel(id, models, area);
    if (model_id && !isInstalled(model_id, models, area)) out.push({ area, model_id });
  };
  if (needsOcr(d.mode)) check("ocr", d.ocr_model_id);
  if (needsAsr(d.mode)) check("asr", d.asr_model_id);
  return out;
}

function styleStatus(preset: Preset, spec: DraftRenderSpec, libraryStyle: PresetGroupsInput["libraryStyle"]): GroupResult {
  if (!preset.render_spec_defaults) return { status: "same" };
  const strip = (s: DraftRenderSpec["subtitle_style"]) => ({ ...s, font_artifact_id: null, font_size_px: 0 });
  const p = completeRenderSpec(preset.render_spec_defaults);
  let wanted = p.subtitle_style;
  if (preset.subtitle_style_id && libraryStyle !== undefined) {
    if (libraryStyle === null) return { status: "unknown" };
    // The library style replaces every presentation field; the position fields stay the preset's (engine `merge_library_style`).
    wanted = { ...wanted, ...libraryStyle.style };
  }
  return { status: deepEqual(strip(wanted), strip(spec.subtitle_style)) ? "same" : "differs" };
}

function extractionStatus(preset: Preset, form: ExtractionFormValue, models: ModelState[]): GroupResult {
  const d = preset.extraction_defaults;
  if (!d) return { status: "same" };
  const mode: ExtractionMode = d.mode;
  let differs = d.mode !== form.mode || d.sample_fps !== form.sample_fps || d.ocr_merge_gap_ms !== form.ocr_merge_gap_ms;
  let reason: GroupResult["reason"];
  const areas: ["ocr" | "asr", string | null | undefined, string | null][] = [];
  if (needsOcr(mode)) areas.push(["ocr", d.ocr_model_id, form.ocr_model_id]);
  if (needsAsr(mode)) areas.push(["asr", d.asr_model_id, form.asr_model_id]);
  for (const [area, presetId, videoId] of areas) {
    const want = resolvedModel(presetId, models, area);
    if (want !== resolvedModel(videoId, models, area)) differs = true;
    if (!isInstalled(want, models, area)) reason = "modelNotInstalled";
  }
  // A preset model that is not installed is only a reason for a difference, never one on its own.
  return differs ? { status: "differs", ...(reason ? { reason } : {}) } : { status: "same" };
}

function voiceStatus(i: PresetGroupsInput): GroupResult {
  const wanted = i.preset.voice?.reference_asset_id ?? null;
  if (!wanted) return { status: "presetHasNoVoice" };
  if (i.hasPendingReference) return { status: i.pendingLibraryVoiceId === wanted ? "same" : "differs" };
  if (i.voiceSha256 === null) return { status: "differs" };
  if (i.presetVoiceSha256 === undefined) return { status: "unknown" };
  return { status: i.voiceSha256 === i.presetVoiceSha256 ? "same" : "differs" };
}

function fittingStatus(preset: Preset, localization: LocalizationSettings | null): GroupResult {
  const { translation_profile: profile, fitting } = preset;
  if (!profile && !fitting) return { status: "same" };
  if (!localization) return { status: "differs" };
  if (profile && !deepEqual(profile.glossary ?? {}, localization.translation_profile.glossary ?? {})) return { status: "differs" };
  if (fitting) {
    const f = localization.fitting;
    if (fitting.max_speed !== f.max_speed || fitting.allow_gap_borrow !== f.allow_gap_borrow || fitting.auto_shorten !== f.auto_shorten) return { status: "differs" };
  }
  return { status: "same" };
}

function audioStatus(preset: Preset, spec: DraftRenderSpec): GroupResult {
  if (!preset.render_spec_defaults) return { status: "same" };
  // Added music belongs to the video: a preset never holds any.
  const mix = (s: DraftRenderSpec) => ({ ...s.audio, ...NO_ADDED_MUSIC });
  return { status: deepEqual(mix(completeRenderSpec(preset.render_spec_defaults)), mix(spec)) ? "same" : "differs" };
}

/** The library voice with this content. The transcript is not part of the match, as in the chip's voice row: among voices
 *  with the same content, the one that also says the same is preferred. */
export function voiceByContent<V extends { sha256: string; transcript: string }>(voices: V[], sha256: string | null | undefined, transcript: string | null | undefined): V | null {
  if (!sha256) return null;
  const same = voices.filter((v) => v.sha256 === sha256);
  return same.find((v) => v.transcript === transcript) ?? same[0] ?? null;
}

/** How each stable group of the video compares with the preset's current value. */
export function presetGroups(i: PresetGroupsInput): PresetGroups {
  return {
    style: styleStatus(i.preset, i.spec, i.libraryStyle),
    extraction: extractionStatus(i.preset, i.extraction, i.models),
    voice: voiceStatus(i),
    fitting: fittingStatus(i.preset, i.localization),
    audio: audioStatus(i.preset, i.spec),
  };
}

/** How many groups differ; a preset without a voice, or an unreadable voice library, adds nothing. */
export const differingCount = (groups: PresetGroups): number => PRESET_GROUPS.filter((g) => groups[g].status === "differs").length;

export type ChipState =
  | "none" | "deleted" | "loading"
  | { name: string; differs: number; outdated: boolean };

/** What the chip shows. `preset`: null while the library loads, "missing" when it has no preset with the video's id.
 *  `groups`: null until the voices that the comparison needs have loaded; the count is then 0 and fills in later. */
export function chipState(
  source: { preset_id: string | null; preset_revision: number | null },
  preset: Preset | "missing" | null,
  groups: PresetGroups | null = null,
): ChipState {
  if (!source.preset_id) return "none";
  if (preset === "missing") return "deleted";
  if (preset === null) return "loading";
  return {
    name: preset.name,
    differs: groups ? differingCount(groups) : 0,
    outdated: source.preset_revision !== null && preset.revision > source.preset_revision,
  };
}
