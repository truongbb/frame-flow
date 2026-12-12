// Normalized rectangles: {x, y, width, height} in [0, 1] with a top-left origin.
export interface NormRect { x: number; y: number; width: number; height: number }
export interface Point { x: number; y: number }
export const MIN_RECT_SIDE = 0.01;
const EPS = 1e-9;

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
/** Rounds to 6 decimals so float noise (1 - 0.8 = 0.19999…) never leaks into payloads. */
const r6 = (v: number) => Math.round(v * 1e6) / 1e6;
const rect = (x: number, y: number, width: number, height: number): NormRect => ({ x: r6(x), y: r6(y), width: r6(width), height: r6(height) });

export function isValidNormRect(r: NormRect): boolean {
  const vals = [r.x, r.y, r.width, r.height];
  if (!vals.every((v) => typeof v === "number" && Number.isFinite(v))) return false;
  return r.width > 0 && r.height > 0 && r.x >= -EPS && r.y >= -EPS && r.x + r.width <= 1 + EPS && r.y + r.height <= 1 + EPS;
}
export function clampPoint(p: Point): Point { return { x: clamp01(p.x), y: clamp01(p.y) }; }

/** Clamps both points into the frame; null when either side is below MIN_RECT_SIDE. */
export function rectFromDrag(a: Point, b: Point): NormRect | null {
  const p = clampPoint(a); const q = clampPoint(b);
  const width = Math.abs(q.x - p.x); const height = Math.abs(q.y - p.y);
  if (width < MIN_RECT_SIDE - EPS || height < MIN_RECT_SIDE - EPS) return null;
  return rect(Math.min(p.x, q.x), Math.min(p.y, q.y), width, height);
}
/** Keeps the size and clamps the rectangle inside the frame. */
export function moveRect(r: NormRect, dx: number, dy: number): NormRect {
  return rect(Math.min(Math.max(0, r.x + dx), 1 - r.width), Math.min(Math.max(0, r.y + dy), 1 - r.height), r.width, r.height);
}
export type Handle = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
/** Moves the edges named by the handle; clamps to the frame and keeps each side >= MIN_RECT_SIDE. */
export function resizeRect(r: NormRect, h: Handle, dx: number, dy: number): NormRect {
  let left = r.x, top = r.y, right = r.x + r.width, bottom = r.y + r.height;
  if (h.includes("e")) right = Math.min(1, Math.max(left + MIN_RECT_SIDE, right + dx));
  if (h.includes("w")) left = Math.max(0, Math.min(right - MIN_RECT_SIDE, left + dx));
  if (h.includes("s")) bottom = Math.min(1, Math.max(top + MIN_RECT_SIDE, bottom + dy));
  if (h.includes("n")) top = Math.max(0, Math.min(bottom - MIN_RECT_SIDE, top + dy));
  return rect(left, top, right - left, bottom - top);
}
export function toNormalized(clientX: number, clientY: number, box: Pick<DOMRect, "left" | "top" | "width" | "height">): Point {
  if (box.width <= 0 || box.height <= 0) return { x: 0, y: 0 };
  return { x: (clientX - box.left) / box.width, y: (clientY - box.top) / box.height };
}
/** Letterbox fit of a frame into a box. */
export function aspectBox(frameW: number, frameH: number, boxW: number, boxH: number): { left: number; top: number; width: number; height: number } {
  const scale = Math.min(boxW / frameW, boxH / frameH);
  const width = frameW * scale; const height = frameH * scale;
  return { left: (boxW - width) / 2, top: (boxH - height) / 2, width, height };
}
