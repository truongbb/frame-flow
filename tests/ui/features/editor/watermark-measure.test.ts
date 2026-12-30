import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  clearPlacementInputs, getPlacementInputs, measureWatermarkText, reportImageSize, reportMetrics, usePlacementInputs,
} from "@/features/editor/preview/watermark-measure";

interface MetricCase { text: string; font_size_px: number; advance: number; top: number; bottom: number }
const fixture = JSON.parse(readFileSync(resolve(process.cwd(), "../../tests/fixtures/watermark-text-metrics.json"), "utf8")) as {
  font: string; cases: MetricCase[];
};

afterEach(() => { vi.restoreAllMocks(); Reflect.deleteProperty(document, "fonts"); clearPlacementInputs(); });

const stubContext = (m: Partial<TextMetrics>) => {
  const ctx = { font: "", measureText: vi.fn(() => m) };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
  return ctx;
};

describe("the shared metrics fixture", () => {
  it("names the bundled font and holds finite numbers, with the glyph top above its bottom", () => {
    expect(fixture.font).toBe("NotoSans-Regular.ttf");
    for (const c of fixture.cases) {
      expect(c.text.length).toBeGreaterThan(0);
      expect(c.font_size_px).toBeGreaterThan(0);
      for (const n of [c.advance, c.top, c.bottom]) expect(Number.isFinite(n)).toBe(true);
      expect(c.advance).toBeGreaterThan(0);
      expect(c.bottom).toBeGreaterThan(c.top);
    }
  });
});

describe("measureWatermarkText", () => {
  it("composes the canvas metrics the way drawtext lays the text out", () => {
    const ctx = stubContext({ width: 123.4, actualBoundingBoxAscent: 30, actualBoundingBoxDescent: 7 });
    expect(measureWatermarkText("fam", "Hello", 40)).toEqual({ advance: 123.4, top: -30, bottom: 7 });
    expect(ctx.font).toBe('40px "fam"');
    expect(ctx.measureText).toHaveBeenCalledWith("Hello");
  });

  it("is null until the font is loaded", () => {
    stubContext({ width: 10, actualBoundingBoxAscent: 5, actualBoundingBoxDescent: 1 });
    Object.defineProperty(document, "fonts", { configurable: true, value: { check: vi.fn(() => false) } });
    expect(measureWatermarkText("fam", "Hi", 40)).toBeNull();
    Object.defineProperty(document, "fonts", { configurable: true, value: { check: vi.fn(() => true) } });
    expect(measureWatermarkText("fam", "Hi", 40)).toEqual({ advance: 10, top: -5, bottom: 1 });
  });

  it("is null without a canvas, an empty text or metrics that are not numbers", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    expect(measureWatermarkText("fam", "Hi", 40)).toBeNull();
    stubContext({ width: 10, actualBoundingBoxAscent: 5, actualBoundingBoxDescent: 1 });
    expect(measureWatermarkText("fam", "", 40)).toBeNull();
    expect(measureWatermarkText("fam", "Hi", 0)).toBeNull();
    stubContext({ width: 10 });
    expect(measureWatermarkText("fam", "Hi", 40)).toBeNull();
  });
});

describe("placement inputs", () => {
  it("keeps what a watermark reported and tells the hooks that read it", () => {
    const { result } = renderHook(() => usePlacementInputs("wm"));
    expect(result.current).toEqual({});
    act(() => reportImageSize("wm", { width: 200, height: 100 }));
    expect(result.current.imageSize).toEqual({ width: 200, height: 100 });
    act(() => reportMetrics("wm", { advance: 50, top: -10, bottom: 3 }));
    expect(getPlacementInputs("wm")).toEqual({ imageSize: { width: 200, height: 100 }, metrics: { advance: 50, top: -10, bottom: 3 } });
    expect(getPlacementInputs("other")).toEqual({});
  });

  it("does not notify when the value is the same", () => {
    let renders = 0;
    renderHook(() => { renders += 1; return usePlacementInputs("wm"); });
    act(() => reportImageSize("wm", { width: 1, height: 2 }));
    const before = renders;
    act(() => reportImageSize("wm", { width: 1, height: 2 }));
    expect(renders).toBe(before);
  });

  it("forgets a metric when the report is null", () => {
    reportMetrics("wm", { advance: 1, top: -1, bottom: 1 });
    reportMetrics("wm", null);
    expect(getPlacementInputs("wm").metrics).toBeNull();
  });
});
