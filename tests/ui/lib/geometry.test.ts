import { describe, expect, it } from "vitest";
import { aspectBox, isValidNormRect, moveRect, rectFromDrag, resizeRect, toNormalized } from "@/lib/geometry";

describe("geometry", () => {
  it("rectFromDrag normalizes any drag direction and clamps outside points", () => {
    expect(rectFromDrag({ x: 0.8, y: 0.9 }, { x: 1.4, y: 0.5 })).toEqual({ x: 0.8, y: 0.5, width: 0.2, height: 0.4 });
    expect(rectFromDrag({ x: 0.3, y: 0.3 }, { x: -1, y: -1 })).toEqual({ x: 0, y: 0, width: 0.3, height: 0.3 });
  });
  it("rectFromDrag returns null for zero or sub-minimum area", () => {
    expect(rectFromDrag({ x: 0.2, y: 0.2 }, { x: 0.2, y: 0.6 })).toBeNull();
    expect(rectFromDrag({ x: 0.2, y: 0.2 }, { x: 0.205, y: 0.6 })).toBeNull();
  });
  it("moveRect keeps size and stays inside the frame", () => {
    expect(moveRect({ x: 0.7, y: 0.1, width: 0.2, height: 0.2 }, 0.5, -0.5)).toEqual({ x: 0.8, y: 0, width: 0.2, height: 0.2 });
  });
  it("resizeRect enforces the minimum side and the frame", () => {
    expect(resizeRect({ x: 0.5, y: 0.5, width: 0.2, height: 0.2 }, "se", 1, 1)).toEqual({ x: 0.5, y: 0.5, width: 0.5, height: 0.5 });
    expect(resizeRect({ x: 0.5, y: 0.5, width: 0.2, height: 0.2 }, "se", -1, -1)).toEqual({ x: 0.5, y: 0.5, width: 0.01, height: 0.01 });
    expect(resizeRect({ x: 0.5, y: 0.5, width: 0.2, height: 0.2 }, "nw", -1, 0.5)).toEqual({ x: 0, y: 0.69, width: 0.7, height: 0.01 });
  });
  it("isValidNormRect rejects NaN, negative, zero-area and overflow", () => {
    expect(isValidNormRect({ x: 0, y: 0, width: 1, height: 1 })).toBe(true);
    expect(isValidNormRect({ x: Number.NaN, y: 0, width: 0.1, height: 0.1 })).toBe(false);
    expect(isValidNormRect({ x: -0.1, y: 0, width: 0.1, height: 0.1 })).toBe(false);
    expect(isValidNormRect({ x: 0.1, y: 0.1, width: 0, height: 0.1 })).toBe(false);
    expect(isValidNormRect({ x: 0.95, y: 0, width: 0.1, height: 0.1 })).toBe(false);
  });
  it("aspectBox letterboxes a 9:16 frame in a 16:9 box", () => {
    expect(aspectBox(1080, 1920, 1600, 900)).toEqual({ left: 546.875, top: 0, width: 506.25, height: 900 });
    expect(toNormalized(150, 50, { left: 100, top: 0, width: 100, height: 100 })).toEqual({ x: 0.5, y: 0.5 });
  });
});
