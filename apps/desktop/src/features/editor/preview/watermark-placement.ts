import type { NormalizedRect, Watermark } from "@/lib/api/types";

/**
 * Where an anchor-placed watermark lands in an output frame. Mirror of the engine's
 * `media/render/watermark_placement.py`; both are checked against
 * `tests/fixtures/watermark-placement.json`. Sizes are output pixels, the result is fractions.
 */

/** drawtext's border width when a text watermark sets none (engine `plan.py`). */
export const DEFAULT_TEXT_OUTLINE_PX = 2;
/** The text box adds this fraction of the font size to the width (half on each side). */
export const TEXT_PAD_FACTOR = 0.2;

export interface ImageSize { width: number; height: number }

/** drawtext-compatible metrics of one text at `font_size_px`: `top` is negative above the baseline. */
export interface TextMetrics { advance: number; top: number; bottom: number }

export interface PlacementInputs { imageSize?: ImageSize | null; metrics?: TextMetrics | null }

type Axis = 0 | 1 | 2;
const COLUMNS: Record<string, Axis> = { left: 0, center: 1, right: 2 };
const ROWS: Record<string, Axis> = { top: 0, middle: 1, bottom: 2 };

function anchorParts(anchor: string): [Axis, Axis] {
  if (anchor === "center") return [1, 1];
  const [row, column] = anchor.split("_");
  return [ROWS[row], COLUMNS[column]];
}

const outlineOf = (w: Watermark) => w.outline_px ?? DEFAULT_TEXT_OUTLINE_PX;

/** Pixel size of a text watermark's box (plan decision 3). */
export function textBox(w: Watermark, metrics: TextMetrics): { width: number; height: number } {
  const size = w.font_size_px ?? 0;
  const outline = outlineOf(w);
  return {
    width: Math.ceil(metrics.advance + 2 * outline + TEXT_PAD_FACTOR * size),
    height: Math.ceil(metrics.bottom - metrics.top + 2 * outline),
  };
}

/** Where the text's origin sits inside the box, in output pixels; only a placed text watermark has one. */
export function textInset(w: Watermark): { x: number; y: number } {
  if (!w.placement || w.kind !== "text") return { x: 0, y: 0 };
  const outline = outlineOf(w);
  return { x: outline + (TEXT_PAD_FACTOR / 2) * (w.font_size_px ?? 0), y: outline };
}

function axis(aligned: Axis, out: number, margin: number, size: number): number {
  const pos = aligned === 0 ? margin : aligned === 1 ? (out - size) / 2 : out - margin - size;
  return Math.min(Math.max(pos, 0), out - size);
}

/**
 * The watermark's rect in an `outW`×`outH` frame. No placement gives `w.rect`; a placement whose
 * input is missing (image size or metrics not known yet) also gives `w.rect`, the last resolved value.
 */
export function resolveWatermarkRect(w: Watermark, outW: number, outH: number, inputs: PlacementInputs = {}): NormalizedRect {
  const placement = w.placement;
  if (!placement) return w.rect;
  let width: number;
  let height: number;
  if (w.kind === "image") {
    const size = inputs.imageSize;
    if (!size || size.width <= 0 || size.height <= 0) return w.rect;
    width = (placement.width_pct / 100) * outW;
    height = (width * size.height) / size.width;
  } else {
    if (!inputs.metrics || w.font_size_px == null) return w.rect;
    ({ width, height } = textBox(w, inputs.metrics));
  }
  width = Math.min(width, outW);
  height = Math.min(height, outH);
  const [row, column] = anchorParts(placement.anchor);
  const x = axis(column, outW, (placement.margin_x_pct / 100) * outW, width);
  const y = axis(row, outH, (placement.margin_y_pct / 100) * outH, height);
  return { x: x / outW, y: y / outH, width: width / outW, height: height / outH };
}

/** True when `next` differs from the resolved rect by more than `eps` on any side: the user moved it. */
export function rectChanged(resolved: NormalizedRect, next: NormalizedRect, eps = 1e-4): boolean {
  return (
    Math.abs(resolved.x - next.x) > eps ||
    Math.abs(resolved.y - next.y) > eps ||
    Math.abs(resolved.width - next.width) > eps ||
    Math.abs(resolved.height - next.height) > eps
  );
}
