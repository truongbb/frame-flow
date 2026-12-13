import { describe, expect, it } from "vitest";
import {
  computeStageLayout,
  displayDeltaToOutputNorm,
  displayDeltaToSourceNorm,
  MIN_RECT_SIZE,
  moveRect,
  outputNormToDisplay,
  resizeRect,
  sourceNormToDisplay,
} from "@/features/editor/preview/geometry";
import type { PreviewGeometry } from "@/lib/api/pending-owner-types";

const g: PreviewGeometry = {
  source_width: 1920,
  source_height: 1080,
  crop_x: 656,
  crop_y: 0,
  crop_width: 608,
  crop_height: 1080,
  output_width: 608,
  output_height: 1080,
  content_x: 0,
  content_y: 0,
  content_width: 608,
  content_height: 1080,
};
describe("stage geometry", () => {
  it("fits output into the container preserving aspect", () => {
    const l = computeStageLayout(
      { ...g, output_width: 1080, output_height: 1920 },
      false,
      { width: 800, height: 600 },
      "output",
    );
    expect(l.stage).toEqual({ x: 231.25, y: 0, width: 337.5, height: 600 });
  });
  it("maps source points through centered crop and mirror", () => {
    const l = computeStageLayout(
      g,
      true,
      { width: 608, height: 1080 },
      "output",
    );
    expect(sourceNormToDisplay(l, g, { x: 656 / 1920, y: 0 })).toEqual({
      x: 608,
      y: 0,
    });
    expect(sourceNormToDisplay(l, g, { x: 1264 / 1920, y: 1 })).toEqual({
      x: 0,
      y: 1080,
    });
  });
  it("drag on a mirrored, cropped stage moves mask in source space and clamps to frame", () => {
    const l = computeStageLayout(
        g,
        true,
        { width: 608, height: 1080 },
        "output",
      ),
      d = displayDeltaToSourceNorm(l, g, 100, 0);
    expect(d.dx).toBeCloseTo(-100 / 1920, 5);
    expect(
      moveRect({ x: 0.02, y: 0.5, width: 0.3, height: 0.1 }, d.dx * 10, 0),
    ).toEqual({ x: 0, y: 0.5, width: 0.3, height: 0.1 });
  });
  it("source mode shows entire uncropped source", () => {
    const l = computeStageLayout(
      g,
      false,
      { width: 1920, height: 1080 },
      "source",
    );
    expect(sourceNormToDisplay(l, g, { x: 0, y: 0 })).toEqual({ x: 0, y: 0 });
    expect(sourceNormToDisplay(l, g, { x: 1, y: 1 })).toEqual({
      x: 1920,
      y: 1080,
    });
  });
  it("resize enforces minimum size and frame bounds", () => {
    const r = resizeRect(
      { x: 0.9, y: 0.9, width: 0.05, height: 0.05 },
      "se",
      1,
      1,
    );
    expect(r.width).toBeCloseTo(0.1);
    expect(r.height).toBeCloseTo(0.1);
    expect(
      resizeRect({ x: 0.5, y: 0.5, width: 0.1, height: 0.1 }, "nw", 0.2, 0.2)
        .width,
    ).toBeCloseTo(MIN_RECT_SIZE);
  });
  it("watermark deltas use output space without mirroring", () => {
    const l = computeStageLayout(
      g,
      true,
      { width: 608, height: 1080 },
      "output",
    );
    expect(displayDeltaToOutputNorm(l, 100, 108)).toEqual({
      dx: 100 / 608,
      dy: 0.1,
    });
    expect(outputNormToDisplay(l, { x: 0.5, y: 0.5 })).toEqual({
      x: 304,
      y: 540,
    });
  });
});
