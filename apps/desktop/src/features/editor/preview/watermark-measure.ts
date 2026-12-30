import { useSyncExternalStore } from "react";
import type { ImageSize, PlacementInputs, TextMetrics } from "./watermark-placement";

/**
 * drawtext-compatible metrics of `text` at `sizePx` output pixels, from a canvas: `advance` is the text's width, `top`
 * (negative) and `bottom` are the glyphs' own extents above and below the baseline. Null until the font is loaded, or
 * where no canvas can measure. The engine measures the same way (`media/render/watermark_measure.py`); the shared
 * fixture `tests/fixtures/watermark-text-metrics.json` holds its numbers.
 */
export function measureWatermarkText(family: string, text: string, sizePx: number): TextMetrics | null {
  if (!text || !(sizePx > 0)) return null;
  const font = `${sizePx}px "${family}"`;
  // check() is false while a face that matches is still loading; with no FontFace API there is nothing to wait for.
  if (document.fonts?.check && !document.fonts.check(font)) return null;
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return null;
  ctx.font = font;
  const m = ctx.measureText(text);
  const advance = m.width;
  const top = -m.actualBoundingBoxAscent;
  const bottom = m.actualBoundingBoxDescent;
  return [advance, top, bottom].every(Number.isFinite) ? { advance, top, bottom } : null;
}

/**
 * What a placed watermark needs besides its own fields to land where the export puts it: the natural size of its
 * image, or the metrics of its text. The watermark's content reports them here once the image or font is ready, and
 * everything that draws or edits the rect (stage, fields, box writes) reads them back by watermark id.
 */
const store = new Map<string, PlacementInputs>();
const listeners = new Set<() => void>();
let version = 0;
const EMPTY: PlacementInputs = Object.freeze({});

function update(id: string, patch: PlacementInputs): void {
  const before = store.get(id) ?? EMPTY;
  const same = (Object.keys(patch) as (keyof PlacementInputs)[]).every((k) => JSON.stringify(before[k] ?? null) === JSON.stringify(patch[k] ?? null));
  if (same && (Object.keys(patch) as (keyof PlacementInputs)[]).every((k) => k in before)) return;
  store.set(id, { ...before, ...patch });
  version += 1;
  listeners.forEach((l) => l());
}

export function reportImageSize(id: string, imageSize: ImageSize | null): void { update(id, { imageSize }); }
export function reportMetrics(id: string, metrics: TextMetrics | null): void { update(id, { metrics }); }
export function getPlacementInputs(id: string): PlacementInputs { return store.get(id) ?? EMPTY; }
export function clearPlacementInputs(): void { store.clear(); version += 1; listeners.forEach((l) => l()); }

const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };

/** The reported inputs of one watermark; the same object until one of them changes. */
export function usePlacementInputs(id: string): PlacementInputs {
  return useSyncExternalStore(subscribe, () => getPlacementInputs(id));
}

/** Changes whenever any watermark reports; for a component that resolves a whole list through `getPlacementInputs`. */
export function usePlacementVersion(): number {
  return useSyncExternalStore(subscribe, () => version);
}
