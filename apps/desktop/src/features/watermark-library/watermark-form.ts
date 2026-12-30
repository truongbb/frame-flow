import type { MessageKey, T } from "@/i18n";
import { engineText, errorMessage } from "@/i18n/engine";
import type {
  NormalizedRect, Watermark, WatermarkAnchor, WatermarkLibraryCreate, WatermarkLibraryItem, WatermarkLibraryUpdate,
} from "@/lib/api/types";
import { toApiError } from "@/lib/use-resource";

/** The engine's limit for a library item's name is 1–120 characters. */
export const NAME_MAX = 120;
export const FONT_SIZE_RANGE = { min: 8, max: 200 } as const;
export const OUTLINE_RANGE = { min: 0, max: 20 } as const;
export const MARGIN_RANGE = { min: 0, max: 50 } as const;
export const WIDTH_RANGE = { min: 1, max: 100 } as const;
export const DEFAULT_MARGIN_PCT = 3;
export const DEFAULT_WIDTH_PCT = 15;

/** The two fixed frames every preview uses, so a card always looks the same whatever the window size. */
export const FRAMES = {
  portrait: { width: 1080, height: 1920 },
  landscape: { width: 1920, height: 1080 },
} as const;
export type FrameKind = keyof typeof FRAMES;
/** The neutral grey behind a preview, so both white and dark watermarks show. */
export const FRAME_COLOUR = "#2f343d";

/** The nine quick positions as the grid shows them, row by row. */
export const ANCHOR_ROWS: readonly (readonly WatermarkAnchor[])[] = [
  ["top_left", "top_center", "top_right"],
  ["middle_left", "center", "middle_right"],
  ["bottom_left", "bottom_center", "bottom_right"],
];

/** The translated name of each anchor. */
export const ANCHOR_LABELS: Record<WatermarkAnchor, MessageKey> = {
  top_left: "watermarkLibrary.anchor.top_left", top_center: "watermarkLibrary.anchor.top_center", top_right: "watermarkLibrary.anchor.top_right",
  middle_left: "watermarkLibrary.anchor.middle_left", center: "watermarkLibrary.anchor.center", middle_right: "watermarkLibrary.anchor.middle_right",
  bottom_left: "watermarkLibrary.anchor.bottom_left", bottom_center: "watermarkLibrary.anchor.bottom_center", bottom_right: "watermarkLibrary.anchor.bottom_right",
};

/** Everything the editor holds. Opacity is a percent here (the engine's is 0–1); colours are `#RRGGBBAA`. */
export interface WatermarkForm {
  name: string;
  kind: "text" | "image";
  text: string;
  fontSizePx: number;
  fontColor: string;
  outlineColor: string;
  outlinePx: number;
  opacityPct: number;
  mode: "anchor" | "free";
  anchor: WatermarkAnchor;
  marginXPct: number;
  marginYPct: number;
  widthPct: number;
  freeRect: NormalizedRect;
}

export const EMPTY_FORM: WatermarkForm = {
  name: "", kind: "text", text: "", fontSizePx: 64, fontColor: "#FFFFFFFF", outlineColor: "#000000FF", outlinePx: 2,
  opacityPct: 100, mode: "anchor", anchor: "bottom_right", marginXPct: DEFAULT_MARGIN_PCT, marginYPct: DEFAULT_MARGIN_PCT,
  widthPct: DEFAULT_WIDTH_PCT, freeRect: { x: 0.8, y: 0.9, width: 0.15, height: 0.06 },
};

export function formFromItem(item: WatermarkLibraryItem): WatermarkForm {
  const p = item.placement;
  const anchored = p.mode === "anchor";
  return {
    ...EMPTY_FORM,
    name: item.name,
    kind: item.kind,
    text: item.text ?? "",
    fontSizePx: item.font_size_px ?? EMPTY_FORM.fontSizePx,
    fontColor: item.font_color ?? EMPTY_FORM.fontColor,
    outlineColor: item.outline_color ?? EMPTY_FORM.outlineColor,
    outlinePx: item.outline_px ?? EMPTY_FORM.outlinePx,
    opacityPct: Math.round(item.opacity * 100),
    mode: anchored ? "anchor" : "free",
    ...(anchored
      ? { anchor: p.anchor, marginXPct: p.margin_x_pct, marginYPct: p.margin_y_pct, widthPct: p.width_pct }
      : { freeRect: p.rect }),
  };
}

type Fields = Omit<WatermarkLibraryCreate, "name">;

/** The fields both create and update send. Image items carry no text or font values; text items carry no width. */
function fieldsOf(form: WatermarkForm): Fields {
  const text = form.kind === "text";
  return {
    kind: form.kind,
    text: text ? form.text.trim() : null,
    font_size_px: text ? form.fontSizePx : null,
    font_color: text ? form.fontColor : null,
    outline_color: text ? form.outlineColor : null,
    outline_px: text ? form.outlinePx : null,
    opacity: form.opacityPct / 100,
    placement: form.mode === "anchor"
      ? { mode: "anchor", anchor: form.anchor, margin_x_pct: form.marginXPct, margin_y_pct: form.marginYPct, width_pct: form.widthPct }
      : { mode: "free", rect: form.freeRect },
  };
}

export function createPayload(form: WatermarkForm): WatermarkLibraryCreate {
  return { name: form.name.trim(), ...fieldsOf(form) };
}

export function updatePayload(form: WatermarkForm, expectedRevision: number, clearFont: boolean): WatermarkLibraryUpdate {
  return { name: form.name.trim(), ...fieldsOf(form), expected_revision: expectedRevision, clear_font: clearFont };
}

export type FormErrors = Partial<Record<"name" | "text" | "image" | "size" | "outline", true>>;

/** Which fields cannot be saved yet. An image item needs an image, either already stored or picked. */
export function validateForm(form: WatermarkForm, hasImage: boolean): FormErrors {
  const errors: FormErrors = {};
  const name = form.name.trim();
  if (!name || name.length > NAME_MAX) errors.name = true;
  if (form.kind === "text") {
    if (!form.text.trim()) errors.text = true;
    if (!(form.fontSizePx >= FONT_SIZE_RANGE.min && form.fontSizePx <= FONT_SIZE_RANGE.max)) errors.size = true;
    if (!(form.outlinePx >= OUTLINE_RANGE.min && form.outlinePx <= OUTLINE_RANGE.max)) errors.outline = true;
  } else if (!hasImage) errors.image = true;
  return errors;
}

/** A stand-in rect for a placed watermark until its image size or text metrics are known: the preview resolves the real one. */
function placeholderRect(form: WatermarkForm): NormalizedRect {
  return form.mode === "free" ? form.freeRect : { x: 0.5, y: 0.5, width: form.kind === "image" ? form.widthPct / 100 : 0.3, height: 0.1 };
}

/** The `Watermark` the shared preview draws for the form's values (no artifacts: the files come in as URLs). */
export function previewWatermark(form: WatermarkForm, id: string): Watermark {
  const fields = fieldsOf(form);
  return {
    id, enabled: true, kind: form.kind, opacity: fields.opacity,
    text: fields.text, font_size_px: fields.font_size_px, font_color: fields.font_color,
    outline_color: fields.outline_color, outline_px: fields.outline_px,
    rect: placeholderRect(form),
    placement: form.mode === "anchor" && fields.placement?.mode === "anchor" ? fields.placement : null,
    image_artifact_id: null, font_artifact_id: null,
  };
}

/** The same for a stored item, as its card shows it. */
export function previewWatermarkOfItem(item: WatermarkLibraryItem, id: string): Watermark {
  return previewWatermark(formFromItem(item), id);
}

/** A name for a copy: "Name (2)", "Name (3)", the first one no item has. */
export function copyName(name: string, taken: readonly string[]): string {
  const base = name.replace(/ \(\d+\)$/, "");
  const used = new Set(taken);
  for (let n = 2; ; n++) {
    const suffix = ` (${n})`;
    const candidate = `${base.slice(0, NAME_MAX - suffix.length)}${suffix}`;
    if (!used.has(candidate)) return candidate;
  }
}

/**
 * Error text for a failed library call: the engine's field errors first, translated where known; the rest through
 * `errorMessage` with the error's `details`, so LIBRARY_ITEM_IN_USE names the presets that use the item.
 */
export function libraryErrorText(t: T, e: unknown): string {
  const err = toApiError(e);
  const fieldErrors = Object.values(err.fieldErrors).flat();
  if (fieldErrors.length > 0 && err.code !== "LIBRARY_ITEM_IN_USE") return fieldErrors.map((text) => engineText(t, text)).join(" ");
  return errorMessage(t, err.code, err.message, err.details);
}
