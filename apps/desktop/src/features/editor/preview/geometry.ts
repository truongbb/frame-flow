import type { PreviewGeometry } from "@/lib/api/pending-owner-types";

export interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}
export type Rect = Box;
export type StageMode = "output" | "source";
export interface StageLayout {
  mode: StageMode;
  mirror: boolean;
  stage: Box;
  content: Box;
  video: Box;
  outputScale: number;
}
export const MIN_RECT_SIZE = 0.01;

export function computeStageLayout(
  g: PreviewGeometry,
  mirror: boolean,
  container: { width: number; height: number },
  mode: StageMode,
): StageLayout {
  const frameW = mode === "output" ? g.output_width : g.source_width;
  const frameH = mode === "output" ? g.output_height : g.source_height;
  const scale = Math.min(container.width / frameW, container.height / frameH);
  const stage: Box = {
    x: (container.width - frameW * scale) / 2,
    y: (container.height - frameH * scale) / 2,
    width: frameW * scale,
    height: frameH * scale,
  };
  const content =
    mode === "output"
      ? {
          x: stage.x + g.content_x * scale,
          y: stage.y + g.content_y * scale,
          width: g.content_width * scale,
          height: g.content_height * scale,
        }
      : {
          x: stage.x + (g.crop_x / g.source_width) * stage.width,
          y: stage.y + (g.crop_y / g.source_height) * stage.height,
          width: (g.crop_width / g.source_width) * stage.width,
          height: (g.crop_height / g.source_height) * stage.height,
        };
  const video =
    mode === "output"
      ? {
          x: content.x - (g.crop_x / g.crop_width) * content.width,
          y: content.y - (g.crop_y / g.crop_height) * content.height,
          width: (g.source_width / g.crop_width) * content.width,
          height: (g.source_height / g.crop_height) * content.height,
        }
      : { ...stage };
  return {
    mode,
    mirror,
    stage,
    content,
    video,
    outputScale: mode === "output" ? scale : stage.width / g.output_width,
  };
}
export function sourceNormToDisplay(
  l: StageLayout,
  g: PreviewGeometry,
  p: { x: number; y: number },
): { x: number; y: number } {
  if (l.mode === "source")
    return {
      x: l.stage.x + p.x * l.stage.width,
      y: l.stage.y + p.y * l.stage.height,
    };
  const u = p.x * g.source_width - g.crop_x,
    v = p.y * g.source_height - g.crop_y;
  const um = l.mirror ? g.crop_width - u : u;
  return {
    x: l.content.x + (um * l.content.width) / g.crop_width,
    y: l.content.y + (v * l.content.height) / g.crop_height,
  };
}
export function displayDeltaToSourceNorm(
  l: StageLayout,
  g: PreviewGeometry,
  dx: number,
  dy: number,
): { dx: number; dy: number } {
  if (l.mode === "source")
    return { dx: dx / l.stage.width, dy: dy / l.stage.height };
  return {
    dx:
      ((l.mirror ? -dx : dx) * g.crop_width) / l.content.width / g.source_width,
    dy: (dy * g.crop_height) / l.content.height / g.source_height,
  };
}
export function outputNormToDisplay(
  l: StageLayout,
  p: { x: number; y: number },
): { x: number; y: number } {
  return {
    x: l.stage.x + p.x * l.stage.width,
    y: l.stage.y + p.y * l.stage.height,
  };
}
export function displayDeltaToOutputNorm(
  l: StageLayout,
  dx: number,
  dy: number,
): { dx: number; dy: number } {
  return { dx: dx / l.stage.width, dy: dy / l.stage.height };
}
export function moveRect(r: Rect, dx: number, dy: number): Rect {
  const x = Math.max(0, Math.min(1 - r.width, r.x + dx));
  const y = Math.max(0, Math.min(1 - r.height, r.y + dy));
  return { ...r, x, y };
}
export type Handle = "n" | "s" | "e" | "w" | "nw" | "ne" | "sw" | "se";
export function resizeRect(r: Rect, h: Handle, dx: number, dy: number): Rect {
  let { x, y, width, height } = r;
  if (h.includes("e"))
    width = Math.max(MIN_RECT_SIZE, Math.min(1 - x, width + dx));
  else if (h.includes("w")) {
    const nx = Math.max(0, Math.min(x + width - MIN_RECT_SIZE, x + dx));
    width = x + width - nx;
    x = nx;
  }
  if (h.includes("s"))
    height = Math.max(MIN_RECT_SIZE, Math.min(1 - y, height + dy));
  else if (h.includes("n")) {
    const ny = Math.max(0, Math.min(y + height - MIN_RECT_SIZE, y + dy));
    height = y + height - ny;
    y = ny;
  }
  return { x, y, width, height };
}
