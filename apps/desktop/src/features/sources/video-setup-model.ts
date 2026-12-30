// Pure model of the per-video setup page (plan B §B2.3): boxes drawn on the video map onto the
// stored RenderSpec, and the draft maps onto the single PUT /sources/{id}/setup save.
import type {
  EditorState, ExtractionMode, LocalizationSettings, Mask, MaterializePresetResponse, NormalizedRect, PresetValue, SetupPut,
  SetupStatus, SourceDetail, SubtitleStyle, Watermark,
} from "@/lib/api/types";
import type { EditableRect } from "@/lib/ui/RegionEditor";
import { completeRenderSpec, stripSpecUi, type DraftRenderSpec } from "@/features/editor/model";
import { DEFAULT_TEXT_OUTLINE_PX, rectChanged, resolveWatermarkRect, TEXT_PAD_FACTOR } from "@/features/editor/preview/watermark-placement";
import { translate, type MessageKey } from "@/i18n";
import type { ExtractionFormValue } from "./extraction-form";

export type SetupBoxKind = "subtitle" | "logo" | "watermark";
export type SetupBox = EditableRect & { kind: SetupBoxKind };

export const SUBTITLE_BOX_ID = "subtitle-box";
export const REGION_BOX_PREFIX = "caption-region:";
export const SAMPLE_LINE = "Phụ đề tiếng Việt mẫu…";
/** Same default as the engine's normalize_subtitle_box_masks. */
export const SUBTITLE_BLUR_RADIUS = 20;
const LOGO_BLUR_RADIUS = 12;
/** SubtitleStyle.font_size_px default (engine domain/render.py). */
export const DEFAULT_FONT_SIZE_PX = 48;
/** A size for two subtitle lines inside a box of this height (source pixels), within the engine's 8..200 range. */
export function fontSizeForBox(boxHeightPx: number): number {
  return Math.min(120, Math.max(16, Math.round(boxHeightPx * 0.4)));
}
/** Engine rule (services/setup.py): box width and height ≥ 1% of the frame. */
export const MIN_BOX_FRACTION = 0.01;

export interface SetupDraft {
  render_spec: DraftRenderSpec;
  localization_settings: LocalizationSettings | null;
  extraction_mode: ExtractionMode;
  /** Style fields a library style or an applied preset set and the user did not edit since: not the user's (design 7.6). Sent on save. Absent: none. */
  library_style_fields?: string[];
}

export const OCR_MODES: ReadonlySet<ExtractionMode> = new Set(["ocr", "hybrid"]);

/** Voice providers that clone a reference clip; they follow the per-video engine instead of a provider select. */
export const CLONE_PROVIDERS = ["vizip", "f5", "vieneu"];

export function newId(): string {
  return crypto.randomUUID();
}

/** The setup draft stored for a source (the stored spec, settings and extraction mode). */
export function draftFromServer(editor: EditorState, detail: SourceDetail): SetupDraft {
  // A new video defaults to reading its burned-in subtitles: the box drawn over them is the OCR region.
  const mode = detail.extraction_config?.mode ?? "ocr";
  return { render_spec: completeRenderSpec(editor.render_spec), localization_settings: editor.localization_settings ?? null, extraction_mode: mode, library_style_fields: [] };
}

export function boxesFromSpec(spec: DraftRenderSpec): SetupBox[] {
  const boxes: SetupBox[] = [];
  if (spec.subtitle_box) boxes.push({ id: SUBTITLE_BOX_ID, rect: spec.subtitle_box, label: translate("studio.stage.boxes.subtitle"), tone: "region", kind: "subtitle" });
  const regionMasks = new Set((spec.subtitle_regions ?? []).map((r) => r.mask_id));
  (spec.subtitle_regions ?? []).forEach((r) => boxes.push({ id: `${REGION_BOX_PREFIX}${r.id}`, rect: r.rect,
    label: translate("studio.stage.boxes.subtitle"), tone: "region", kind: "subtitle" }));
  (spec.masks ?? []).filter((m) => m.id !== spec.subtitle_box_mask_id && !regionMasks.has(m.id)).forEach((m, i) =>
    boxes.push({ id: m.id, rect: m.rect, label: translate("studio.regions.logoN", { n: i + 1 }), tone: "mask", kind: "logo" }));
  (spec.watermarks ?? []).forEach((w, i) =>
    boxes.push({ id: w.id, rect: w.rect, label: w.kind === "text" && w.text ? translate("studio.regions.watermarkNamed", { text: w.text }) : translate("studio.regions.watermarkN", { n: i + 1 }), tone: "watermark", kind: "watermark" }));
  return boxes;
}

/**
 * Mirror of the engine's normalize_subtitle_box_masks: the subtitle box owns one mask (blur by default) that follows it.
 * Doing it here too lets the user switch blur/solid fill before the first save; the server keeps the same id.
 */
export function linkSubtitleMask(spec: DraftRenderSpec, makeId: () => string = newId): DraftRenderSpec {
  const linked = spec.subtitle_box_mask_id ?? null;
  const masks = spec.masks ?? [];
  if (!spec.subtitle_box) {
    if (!linked) return spec;
    return { ...spec, subtitle_box_mask_id: null, masks: masks.filter((m) => m.id !== linked) };
  }
  const box = spec.subtitle_box;
  if (linked && masks.some((m) => m.id === linked)) {
    return { ...spec, masks: masks.map((m) => (m.id === linked ? { ...m, rect: box } : m)) };
  }
  const mask: Mask = { id: linked ?? makeId(), rect: box, mode: "blur", blur_radius: SUBTITLE_BLUR_RADIUS, fill_rgba: null, enabled: true };
  return { ...spec, subtitle_box_mask_id: mask.id, masks: [...masks, mask] };
}

/** Writes the edited boxes back into the spec; untouched fields of existing masks/watermarks are kept. A watermark whose box
 *  really moved (more than `rectChanged`'s tolerance) leaves its `placement` (set to null): the rect is then the user's; one that
 *  did not move keeps its placement and its stored rect. `resolveRect`: the rect the stage showed for a watermark (its placement
 *  resolved), when that is not its stored rect. */
export function applyBoxes(
  spec: DraftRenderSpec, boxes: SetupBox[], makeId: () => string = newId, resolveRect: (w: Watermark) => NormalizedRect = (w) => w.rect,
): DraftRenderSpec {
  const subtitle = boxes.find((b) => b.id === SUBTITLE_BOX_ID);
  const linked = spec.subtitle_box_mask_id ?? null;
  const oldMasks = new Map((spec.masks ?? []).map((m) => [m.id, m]));
  const oldMarks = new Map((spec.watermarks ?? []).map((w) => [w.id, w]));
  const logos: Mask[] = boxes.filter((b) => b.kind === "logo").map((b) => {
    const old = oldMasks.get(b.id);
    return old ? { ...old, rect: b.rect } : { id: b.id, rect: b.rect, mode: "blur", blur_radius: LOGO_BLUR_RADIUS, fill_rgba: null, enabled: true };
  });
  const marks: Watermark[] = boxes.filter((b) => b.kind === "watermark").map((b) => {
    const old = oldMarks.get(b.id);
    if (old) {
      if (!old.placement) return { ...old, rect: b.rect };
      // A placed watermark shown at its resolved rect that comes back there has not moved: it keeps its stored rect.
      if (!rectChanged(resolveRect(old), b.rect)) return old;
      // Moved by hand: the rect is the user's now (null like the canvas and the fields, so a merged patch clears it too).
      return { ...old, rect: b.rect, placement: null };
    }
    return { id: b.id, kind: "text", text: "Watermark", image_artifact_id: null, rect: b.rect, opacity: 0.8, enabled: true,
      font_size_px: 48, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2 };
  });
  const linkedMask = linked ? oldMasks.get(linked) : undefined;
  const regions = (spec.subtitle_regions ?? []).flatMap((region) => {
    const box = boxes.find((b) => b.id === `${REGION_BOX_PREFIX}${region.id}`);
    return box ? [{ ...region, rect: box.rect }] : [];
  });
  const regionalMasks = regions.flatMap((r) => {
    const mask = r.mask_id ? oldMasks.get(r.mask_id) : undefined;
    return mask ? [{ ...mask, rect: r.rect, keyframes: (mask.keyframes ?? []).map((k) => ({ ...k, rect: r.rect })) }] : [];
  });
  return linkSubtitleMask({
    ...spec,
    subtitle_box: subtitle?.rect ?? null,
    subtitle_regions: regions,
    masks: [...logos, ...regionalMasks, ...(linkedMask ? [linkedMask] : [])],
    watermarks: marks,
  }, makeId);
}

export function setSubtitleCover(spec: DraftRenderSpec, mode: "blur" | "solid"): DraftRenderSpec {
  const linked = spec.subtitle_box_mask_id;
  if (!linked) return spec;
  return {
    ...spec,
    masks: (spec.masks ?? []).map((m) => (m.id !== linked ? m : mode === "blur"
      ? { ...m, mode, blur_radius: m.blur_radius ?? SUBTITLE_BLUR_RADIUS, fill_rgba: null }
      : { ...m, mode, blur_radius: null, fill_rgba: m.fill_rgba ?? "#000000FF" })),
  };
}

export function subtitleCover(spec: DraftRenderSpec): Mask | null {
  return (spec.masks ?? []).find((m) => m.id === spec.subtitle_box_mask_id) ?? null;
}

/** The engine computes the rect of a watermark it copies for a 1080x1920 frame. This gives the rect for the real `outW`x`outH`
 *  frame from the watermark's `placement`: the image's aspect and the text box are read back from the placeholder (font size and
 *  box are absolute pixels, so they do not depend on the frame). A watermark without a placement is returned as it is. */
export function resolvePlacedForSize(w: Watermark, outW: number, outH: number, placeholder = { width: 1080, height: 1920 }): Watermark {
  if (!w.placement || outW <= 0 || outH <= 0) return w;
  const boxW = w.rect.width * placeholder.width;
  const boxH = w.rect.height * placeholder.height;
  let rect: NormalizedRect;
  if (w.kind === "image") rect = resolveWatermarkRect(w, outW, outH, { imageSize: { width: boxW, height: boxH } });
  else {
    const outline = w.outline_px ?? DEFAULT_TEXT_OUTLINE_PX;
    rect = resolveWatermarkRect(w, outW, outH, {
      metrics: { advance: boxW - 2 * outline - TEXT_PAD_FACTOR * (w.font_size_px ?? 0), top: 0, bottom: boxH - 2 * outline },
    });
  }
  return { ...w, rect };
}

/** Key-order-independent JSON so drafts compare equal however the objects were built. */
export function stableJson(value: unknown): string {
  return JSON.stringify(value, (_k, v: unknown) => (v && typeof v === "object" && !Array.isArray(v)
    ? Object.fromEntries(Object.entries(v as Record<string, unknown>).filter(([, x]) => x !== undefined).sort(([a], [b]) => a.localeCompare(b)))
    : v));
}
/** What counts when two drafts are compared: the UI-only library ids of the watermarks do not, an old draft has no applied fields. */
const comparable = (d: SetupDraft) => ({ ...d, render_spec: stripSpecUi(d.render_spec), library_style_fields: d.library_style_fields ?? [] });
export function sameDraft(a: SetupDraft | null, b: SetupDraft | null): boolean {
  return !!a && !!b && stableJson(comparable(a)) === stableJson(comparable(b));
}

/** Message keys; callers translate them. */
export function setupErrors(draft: SetupDraft): MessageKey[] {
  const errors: MessageKey[] = [];
  const box = draft.render_spec.subtitle_box;
  if (OCR_MODES.has(draft.extraction_mode) && !box) errors.push("studio.errors.boxRequired");
  if (box && (box.width < MIN_BOX_FRACTION || box.height < MIN_BOX_FRACTION)) errors.push("studio.errors.boxTooSmall");
  return errors;
}

export function setupPayload(draft: SetupDraft, editor: EditorState, detail: SourceDetail): SetupPut {
  return {
    expected_editor_revision: editor.editor_revision,
    expected_active_extraction_id: editor.active_extraction_id ?? null,
    expected_extraction_config_revision: detail.extraction_config?.revision ?? null,
    render_spec: stripSpecUi(draft.render_spec),
    extraction_mode: draft.extraction_mode,
    localization_settings: draft.localization_settings,
    ...(draft.library_style_fields?.length ? { library_style_fields: [...draft.library_style_fields] } : {}),
  };
}

const STARTABLE: ReadonlySet<SetupStatus> = new Set(["ready_to_start", "review", "done", "failed"]);
export function canStartFrom(status: SetupStatus): boolean {
  return STARTABLE.has(status);
}


/** Added music is a project file, so a preset holds none. */
export const NO_ADDED_MUSIC = { music_artifact_id: null, music_name: null, music_volume: 0.3 };

/** The fields of `after` that differ from `before`, plus those `owned` by the user: the ones a library style or preset releases. */
export function releasedStyleFields(before: SubtitleStyle, after: SubtitleStyle, owned: readonly string[], fields: readonly string[] = Object.keys(after)): string[] {
  const b = before as unknown as Record<string, unknown>;
  const a = after as unknown as Record<string, unknown>;
  return fields.filter((f) => stableJson(a[f]) !== stableJson(b[f]) || owned.includes(f));
}

/**
 * Apply preset: everything except the boxes, and each kind of box the preset has (its subtitle box — or, for an older
 * preset, its OCR region —, its logo masks, its watermarks). The source keeps its own frozen reference voice here: the
 * preset's library voice reaches the source as a pending reference clip (the studio store sets it), and the capture
 * settings (fps, merge gap, models) go onto the extraction form, which is not part of a SetupDraft.
 *
 * `materialized`: the preset's watermarks and subtitle style as the engine copied them into this project
 * (`POST /sources/{id}/materialize-preset`), library items and the preset's own files included, with new ids. Without it, the
 * preset's own watermarks and style are used as stored, which cannot carry a file: image watermarks and fonts are dropped.
 * The subtitle fields the preset changes (or that the user owned) are put into `library_style_fields`, so Save does not count them
 * as the user's.
 */
export function applyPreset(
  draft: SetupDraft, preset: PresetValue, makeId: () => string = newId, materialized: MaterializePresetResponse | null = null,
): SetupDraft {
  const p = completeRenderSpec(preset.render_spec_defaults ?? {});
  const cur = draft.render_spec;
  // Without a materialized copy, preset fonts and image watermarks are preset-library assets, not project artifacts: keep the source's own font.
  const style = materialized ? materialized.subtitle_style : { ...p.subtitle_style, font_artifact_id: cur.subtitle_style.font_artifact_id ?? null };
  const presetBox = p.subtitle_box ?? preset.extraction_defaults?.region ?? null;
  const presetLogos = p.masks.filter((m) => m.id !== p.subtitle_box_mask_id);
  const presetMarks = materialized ? materialized.watermarks : p.watermarks.filter((w) => w.kind === "text").map((w) => w.font_artifact_id
    ? { ...w, font_artifact_id: null } : w);
  const curLinked = cur.masks.find((m) => m.id === cur.subtitle_box_mask_id);
  const presetLinked = p.masks.find((m) => m.id === p.subtitle_box_mask_id);
  const linked = presetBox ? presetLinked ?? curLinked : curLinked;
  const logos = presetLogos.length ? presetLogos : cur.masks.filter((m) => m.id !== cur.subtitle_box_mask_id);
  const spec: DraftRenderSpec = {
    ...p,
    subtitle_style: style,
    subtitle_box: presetBox ?? cur.subtitle_box,
    subtitle_box_mask_id: linked?.id ?? null,
    masks: linked ? [...logos, linked] : logos,
    // A materialized preset is authoritative, including an intentionally empty list. Falling
    // back to the video's marks here would violate the preset's replacement semantics.
    watermarks: materialized ? presetMarks : (presetMarks.length ? presetMarks : cur.watermarks),
    // The trim and the added music belong to this video, never to a preset.
    transform: { ...p.transform, trim_start_ms: cur.transform.trim_start_ms, trim_end_ms: cur.transform.trim_end_ms },
    audio: {
      ...p.audio, music_artifact_id: cur.audio.music_artifact_id, music_name: cur.audio.music_name, music_volume: cur.audio.music_volume,
    },
  };
  const current = draft.localization_settings;
  // The preset's reference fields name library voices, not this source's clip: the source keeps its own (an asset id is never taken).
  const reference = {
    reference_asset_id: null,
    reference_artifact_id: current?.voice.reference_artifact_id ?? null,
    reference_sha256: current?.voice.reference_sha256 ?? null,
    reference_text: current?.voice.reference_text ?? null,
  };
  const settings: LocalizationSettings | null = preset.voice && preset.translation_profile && preset.fitting
    ? { voice: { ...preset.voice, ...reference }, translation_profile: preset.translation_profile, fitting: preset.fitting }
    : current;
  // The font stays the source's own without a materialized copy: the preset did not set it.
  const fields = Object.keys(style).filter((f) => materialized || f !== "font_artifact_id");
  const applied = releasedStyleFields(cur.subtitle_style, style, cur.user_style_fields, fields);
  return {
    render_spec: linkSubtitleMask(spec, makeId),
    localization_settings: settings,
    extraction_mode: preset.extraction_defaults?.mode ?? draft.extraction_mode,
    library_style_fields: [...new Set([...(draft.library_style_fields ?? []), ...applied])],
  };
}

/** Save as preset: the value `POST /presets/from-source` takes (it creates the library items). Stores the boxes too, so videos of one channel only need a check each. Omitted fields use engine defaults.
 *  `libraryVoiceId`: the library voice that is this video's reference voice, if it has one there; the preset then uses it.
 *  `capture`: the extraction form as edited, like the rest of the draft. */
export function presetFromDraft(name: string, draft: SetupDraft, capture: Omit<ExtractionFormValue, "mode" | "region">, libraryVoiceId: string | null = null): PresetValue {
  const spec = draft.render_spec;
  const settings = draft.localization_settings;
  return {
    name,
    extraction_defaults: {
      mode: draft.extraction_mode,
      region: spec.subtitle_box ?? null,
      sample_fps: capture.sample_fps,
      ocr_merge_gap_ms: capture.ocr_merge_gap_ms,
      asr_model_id: capture.asr_model_id,
      ocr_model_id: capture.ocr_model_id,
    },
    // Image watermarks and own fonts stay in the value: `POST /presets/from-source` moves them into the library. The UI-only
    // library ids do not travel.
    render_spec_defaults: {
      ...stripSpecUi(spec),
      // What this video's user set belongs to the video, not to the preset.
      user_style_fields: [], subtitle_box_user_set: false,
      transform: { ...spec.transform, trim_start_ms: 0, trim_end_ms: null },
      audio: { ...spec.audio, ...NO_ADDED_MUSIC },
    },
    ...(settings ? {
      voice: { ...settings.voice, reference_asset_id: libraryVoiceId, reference_artifact_id: null, reference_sha256: null, reference_text: null },
      translation_profile: settings.translation_profile,
      fitting: settings.fitting,
    } : {}),
    separation: spec.audio.music_mode === "original" ? "off" : "auto",
    auto_run_until: "preview_rendered",
  };
}
