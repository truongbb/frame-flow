import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { rectChanged, resolveWatermarkRect, textInset, type ImageSize, type TextMetrics } from "@/features/editor/preview/watermark-placement";
import type { NormalizedRect, Watermark } from "@/lib/api/types";

interface Case {
  name: string;
  watermark: Watermark;
  out_w: number;
  out_h: number;
  image_size?: ImageSize;
  text_metrics?: TextMetrics;
  expected: NormalizedRect;
}

const fixture = JSON.parse(readFileSync(resolve(process.cwd(), "../../tests/fixtures/watermark-placement.json"), "utf8")) as { cases: Case[] };

describe("resolveWatermarkRect matches the shared fixture", () => {
  it.each(fixture.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const rect = resolveWatermarkRect(c.watermark, c.out_w, c.out_h, { imageSize: c.image_size, metrics: c.text_metrics });
    for (const key of ["x", "y", "width", "height"] as const) expect(rect[key]).toBeCloseTo(c.expected[key], 6);
  });
});

const text = (extra: Partial<Watermark> = {}): Watermark => ({
  id: "5b1f6a1e-9c1a-4c39-9a5e-2f0d7c1b3a41", kind: "text", text: "FF", image_artifact_id: null,
  rect: { x: 0, y: 0, width: 0.1, height: 0.1 }, opacity: 1, font_artifact_id: null, font_size_px: 40,
  font_color: null, outline_color: null, outline_px: null, enabled: true, ...extra,
});
const anchorCenter = { mode: "anchor", anchor: "center", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 } as const;

describe("textInset", () => {
  it("is zero without placement and outline + 10% of the size with it", () => {
    expect(textInset(text({ outline_px: 3 }))).toEqual({ x: 0, y: 0 });
    expect(textInset(text({ outline_px: 3, placement: anchorCenter }))).toEqual({ x: 7, y: 3 });
    expect(textInset(text({ placement: anchorCenter }))).toEqual({ x: 6, y: 2 });
  });
});

describe("rectChanged", () => {
  const r = { x: 0.1, y: 0.2, width: 0.3, height: 0.4 };
  it("ignores float noise and sees a real move or resize", () => {
    expect(rectChanged(r, { ...r })).toBe(false);
    expect(rectChanged(r, { ...r, x: 0.10005 })).toBe(false);
    expect(rectChanged(r, { ...r, x: 0.1002 })).toBe(true);
    expect(rectChanged(r, { ...r, height: 0.41 })).toBe(true);
    expect(rectChanged(r, { ...r, width: 0.301 }, 0.01)).toBe(false);
  });
});
