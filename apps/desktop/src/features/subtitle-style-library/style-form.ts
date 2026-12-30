import type { LibraryStyleValue, SubtitleStyleLibraryCreate, SubtitleStyleLibraryItem, SubtitleStyleLibraryUpdate } from "@/lib/api/types";

export { copyName, libraryErrorText, NAME_MAX } from "@/features/watermark-library/watermark-form";

/** The engine's defaults for a subtitle style's presentation fields. */
export const DEFAULT_STYLE: LibraryStyleValue = {
  background_direction: "horizontal", background_end_rgba: null, background_radius_px: 12, background_rgba: null,
  background_shape: "square", font_family: "Noto Sans", font_size_px: 48, font_weight: 400, outline_color: "#000000FF",
  outline_px: 3, primary_color: "#FFFFFFFF", shadow_px: 0,
};

/** The two fixed frames the sample line is shown on (output pixels), as on the watermark page. */
export const STYLE_FRAMES = {
  portrait: { width: 1080, height: 1920 },
  landscape: { width: 1920, height: 1080 },
} as const;

/** Distance of the sample line from the bottom edge, in output pixels. */
export const SAMPLE_MARGIN_PX = 60;

export interface StyleForm { name: string; style: LibraryStyleValue }

export const EMPTY_STYLE_FORM: StyleForm = { name: "", style: DEFAULT_STYLE };

export function formFromItem(item: SubtitleStyleLibraryItem): StyleForm {
  return { name: item.name, style: { ...DEFAULT_STYLE, ...item.style } };
}

export function createPayload(form: StyleForm): SubtitleStyleLibraryCreate {
  return { name: form.name.trim(), style: form.style };
}

export function updatePayload(form: StyleForm, expectedRevision: number, clearFont: boolean): SubtitleStyleLibraryUpdate {
  return { name: form.name.trim(), style: form.style, expected_revision: expectedRevision, clear_font: clearFont };
}
