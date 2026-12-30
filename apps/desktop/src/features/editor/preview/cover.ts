// The subtitle cover as the export computes it (engine media/render/plan.py `_cover_rect`,
// subtitles.py `drawn_line_rect`), so the Studio shows what the exported video will hide.
// Every rect is source-normalized (0..1 of the display frame); text is measured with an estimate.
import type { Mask, PreviewGeometry, SubtitleStyle } from "@/lib/api/types";

type Rect = Mask["rect"];
type Keyframe = NonNullable<Mask["keyframes"]>[number];

/** Margins around a caption box, in glyph heights: each side horizontally, above and below. */
export const COVER_PAD_X = 0.3;
export const COVER_PAD_Y = 0.25;

/** One line's glyph height; a keyframe saved before the engine measured it falls back to its box. */
export function glyphHeight(k: Pick<Keyframe, "rect" | "glyph_height">): number {
  return k.glyph_height ?? k.rect.height;
}

/** Grow an OCR caption box by the glyph-relative margins, clamped to the frame. */
export function padCover(rect: Rect, glyph: number, aspect = 1): Rect {
  if (!glyph) return rect;
  const padX = COVER_PAD_X * glyph * aspect, padY = COVER_PAD_Y * glyph;
  const left = Math.max(0, rect.x - padX), top = Math.max(0, rect.y - padY);
  const right = Math.min(1, rect.x + rect.width + padX), bottom = Math.min(1, rect.y + rect.height + padY);
  return { x: left, y: top, width: right - left, height: bottom - top };
}

/**
 * The blur for one caption (engine plan `_cover_rect`): exactly as tall as its glyphs (padded a
 * little), and as wide as the caption or the bare Vietnamese line drawn over it, whichever reaches
 * further. A line drawn elsewhere (no vertical overlap) needs no blur.
 */
export function coverRect(caption: Rect, glyph: number, lines: readonly Rect[], aspect = 1): Rect {
  const rect = padCover(caption, glyph, aspect);
  let left = rect.x, right = rect.x + rect.width;
  for (const line of lines) {
    if (line.y < rect.y + rect.height && line.y + line.height > rect.y) {
      left = Math.min(left, line.x);
      right = Math.max(right, line.x + line.width);
    }
  }
  if (left === rect.x && right === rect.x + rect.width) return rect;
  return { ...rect, x: left, width: right - left };
}

/** The part of `rect` inside the lines' extent; null when they do not meet (engine `_clipped`). */
export function clippedTo(rect: Rect, lines: readonly Rect[]): Rect | null {
  if (!lines.length) return null;
  const left = Math.max(rect.x, Math.min(...lines.map((r) => r.x)));
  const top = Math.max(rect.y, Math.min(...lines.map((r) => r.y)));
  const right = Math.min(rect.x + rect.width, Math.max(...lines.map((r) => r.x + r.width)));
  const bottom = Math.min(rect.y + rect.height, Math.max(...lines.map((r) => r.y + r.height)));
  return right <= left || bottom <= top ? null : { x: left, y: top, width: right - left, height: bottom - top };
}

/**
 * Of `lines`, the one nearest in time to `t` (none when empty). Between two lines that is the
 * earlier one up to the middle of the gap and the later one from it (engine `clipped_pieces`).
 */
export function nearestInTime<T extends { start_ms: number; end_ms: number }>(lines: readonly T[], t: number): T[] {
  let best: T | undefined, gap = Infinity;
  for (const s of lines) {
    const d = Math.max(s.start_ms - t, t - s.end_ms, 0);
    if (d < gap || (d === gap && best && s.start_ms > best.start_ms)) { best = s; gap = d; }
  }
  return best ? [best] : [];
}

/** A rect the size of the median caption cover, centred in a given box; null with none (engine `_median_caption`). */
export function medianCaption(covers: readonly Rect[]): ((box: Rect) => Rect) | null {
  if (!covers.length) return null;
  const width = covers.map((r) => r.width).sort((a, b) => a - b)[Math.floor(covers.length / 2)]!;
  const height = covers.map((r) => r.height).sort((a, b) => a - b)[Math.floor(covers.length / 2)]!;
  return (box) => {
    const w = Math.min(width, box.width), h = Math.min(height, box.height);
    return {
      x: Math.min(Math.max(0, box.x + (box.width - w) / 2), 1 - w),
      y: Math.min(Math.max(0, box.y + (box.height - h) / 2), 1 - h),
      width: w,
      height: h,
    };
  };
}

/** The automatic subtitle box is at least this wide (engine caption_cover `REGION_MIN_WIDTH`). */
export const REGION_MIN_WIDTH = 0.9;

/**
 * Whether a subtitle-box keyframe says where its caption is (engine caption_cover `has_own_rect`).
 * Not for an old one repeating a box (`glyph_height` null with the box's rect, or one as wide as the
 * automatic box), nor for the Studio's own windows of a box without keyframes (`glyph_height` 0).
 */
export function hasOwnRect(k: Keyframe, box: Rect | null | undefined, maskRect: Rect): boolean {
  if (k.glyph_height === 0) return false;
  if (k.glyph_height != null) return true;
  const same = (r: Rect | null | undefined) =>
    !!r && r.x === k.rect.x && r.y === k.rect.y && r.width === k.rect.width && r.height === k.rect.height;
  return !same(box) && !same(maskRect) && k.rect.width < REGION_MIN_WIDTH - 1e-6;
}

/** Captions are sampled twice a second; one saved without a glyph height has no lead time yet. */
export const CAPTION_SAMPLE_STEP_MS = 500;

/**
 * When each caption's cover is on (engine caption_cover `caption_windows`): a measured keyframe
 * exactly; an unmeasured one up to 0.5 s longer at each end, but never into the caption before or
 * after it, whose own cover is on by then.
 */
export function captionWindows(keyframes: readonly Keyframe[]): [number, number][] {
  const ends = keyframes.map((k) => k.end_ms).sort((a, b) => a - b);
  const starts = keyframes.map((k) => [k.start_ms, k.glyph_height == null ? 0 : 1] as const)
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return keyframes.map((k) => {
    if (k.glyph_height != null) return [k.start_ms, k.end_ms];
    let before = 0;   // ends at or before this start (bisect_right)
    while (before < ends.length && ends[before]! <= k.start_ms) before++;
    const start = Math.max(0, k.start_ms - CAPTION_SAMPLE_STEP_MS, before ? ends[before - 1]! : 0);
    let after = 0;    // the first start at or after this end (bisect_left on (end, 0))
    while (after < starts.length && starts[after]![0] < k.end_ms) after++;
    let end = k.end_ms + CAPTION_SAMPLE_STEP_MS;
    const next = starts[after];
    if (next) end = Math.max(k.end_ms, Math.min(end, next[0] - (next[1] ? 0 : CAPTION_SAMPLE_STEP_MS)));
    return [start, end];
  });
}

/** The placement of a line centred on the caption it replaces (engine `line_rect`). */
export function lineRect(r: Rect): Rect {
  const centre = r.x + r.width / 2;
  const half = Math.max(r.width / 2, Math.min(0.45, centre, 1 - centre));
  const x = Math.max(0, centre - half);
  return { ...r, x, width: Math.min(1, centre + half) - x };
}

const NEWLINES = /\r\n|\r|\n/;
/** Keep the live cover aligned with the output's conservative text-width estimate. */
function textWidth(line: string, style: SubtitleStyle): number {
  return [...line].reduce((n, c) => n + (c.codePointAt(0)! >= 0x2e80 ? 0.95 : 0.47), 0) * style.font_size_px;
}
function boxPadding(style: SubtitleStyle): number {
  return Math.max(Math.round(style.outline_px), Math.round(style.font_size_px * 0.2));
}

/** Grow a rect to contain the translated line drawn over it (engine `expanded_subtitle_rect`). */
export function expandForText(r: Rect, text: string | null, style: SubtitleStyle | undefined, g: PreviewGeometry): Rect {
  if (!text?.trim() || !style) return r;
  const width = Math.max(...text.split(NEWLINES).map((line) => textWidth(line, style)));
  const pad = boxPadding(style);
  const target = (width + 2 * pad) * g.crop_width / (g.source_width * g.content_width);
  const w = Math.max(r.width, Math.min(1, target)), centre = r.x + r.width / 2;
  const lines = Math.max(1, text.split(NEWLINES).length);
  const targetHeight = (lines * style.font_size_px * 1.5 + 2 * Math.max(pad, style.outline_px + style.shadow_px))
    * g.crop_height / (g.source_height * g.content_height);
  const h = Math.max(r.height, Math.min(1, targetHeight));
  const cy = r.y + r.height / 2;
  return {
    ...r,
    x: w <= r.width ? r.x : Math.min(Math.max(0, centre - w / 2), 1 - w),
    y: h <= r.height ? r.y : Math.min(Math.max(0, cy - h / 2), 1 - h),
    width: w,
    height: h,
  };
}

function wrap(text: string, avail: number, style: SubtitleStyle): string[] {
  const out: string[] = [];
  for (const paragraph of text.split(NEWLINES)) {
    let current = "";
    for (const word of paragraph.split(/\s+/).filter(Boolean)) {
      const next = current ? `${current} ${word}` : word;
      if (current && textWidth(next, style) > avail) { out.push(current); current = word; }
      else current = next;
    }
    if (current) out.push(current);
  }
  return out.length ? out : [""];
}

/**
 * The area the translated text takes when placed in `placement`: the wrapped lines with their
 * outline or background box, centred on the (widened) placement, not the whole placement
 * (engine `drawn_line_rect`).
 */
export function drawnLineRect(
  placement: Rect, text: string | null, style: SubtitleStyle | undefined, g: PreviewGeometry,
): Rect | null {
  if (!text?.trim() || !style) return null;
  const box = expandForText(placement, text, style, g);
  const scaleX = Math.max(1, g.source_width * g.content_width / g.crop_width);
  const scaleY = Math.max(1, g.source_height * g.content_height / g.crop_height);
  const size = style.font_size_px, pad = boxPadding(style);
  const area = box.width * scaleX;
  let side = pad;
  let lines = wrap(text, Math.max(1, area - 2 * side), style);
  if (style.background_rgba != null && style.background_shape !== "square") {
    // As the export's rounded boxes: big corners push the text in from the box's sides.
    for (let i = 0; i < 3; i++) {
      const half = (lines.length * size + 2 * pad) / 2;
      const radius = style.background_shape === "pill" ? half : Math.min(style.background_radius_px, half);
      const inset = pad + 0.15 * size, rest = Math.max(0, radius - inset);
      const wider = Math.max(pad, Math.ceil(radius - Math.sqrt(Math.max(0, radius * radius - rest * rest))));
      if (wider === side) break;
      side = wider;
      lines = wrap(text, Math.max(1, area - 2 * side), style);
    }
  }
  const [edgeX, edgeY] = style.background_rgba == null
    ? [style.outline_px + style.shadow_px, style.outline_px + style.shadow_px]
    : [side, pad];
  const longest = Math.max(0, ...lines.map((line) => textWidth(line, style)));
  const width = Math.min(box.width, 1, (longest + 2 * edgeX) / scaleX);
  // The bundled and uploaded faces report their own metrics: one font size per line.
  const height = Math.min(1, (lines.length * size + 2 * edgeY) / scaleY);
  const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  return {
    x: Math.min(Math.max(0, cx - width / 2), 1 - width),
    y: Math.min(Math.max(0, cy - height / 2), 1 - height),
    width,
    height,
  };
}

/** The followed caption each translated line sits on: the one shown longest during it. */
export function captionLines<T extends { start_ms: number; end_ms: number }>(
  captions: readonly Keyframe[], lines: readonly T[],
): T[][] {
  const owned: T[][] = captions.map(() => []);
  const order = captions.map((_, i) => i).sort((a, b) => captions[a]!.start_ms - captions[b]!.start_ms);
  let first = 0;   // captions before it end before any later line starts
  for (const s of [...lines].sort((a, b) => a.start_ms - b.start_ms)) {
    while (first < order.length && captions[order[first]!]!.end_ms <= s.start_ms) first++;
    let best = -1, longest = 0;
    for (let n = first; n < order.length && captions[order[n]!]!.start_ms < s.end_ms; n++) {
      const k = captions[order[n]!]!;
      const overlap = Math.min(k.end_ms, s.end_ms) - Math.max(k.start_ms, s.start_ms);
      if (overlap > longest) { best = order[n]!; longest = overlap; }
    }
    if (best >= 0) owned[best]!.push(s);
  }
  return owned;
}
