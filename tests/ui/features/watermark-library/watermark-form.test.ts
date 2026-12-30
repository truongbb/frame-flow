import { describe, expect, it } from "vitest";
import {
  copyName, createPayload, EMPTY_FORM, formFromItem, previewWatermark, updatePayload, validateForm, type WatermarkForm,
} from "@/features/watermark-library/watermark-form";
import { resolveWatermarkRect } from "@/features/editor/preview/watermark-placement";
import type { WatermarkLibraryItem } from "@/lib/api/types";

const form = (over: Partial<WatermarkForm> = {}): WatermarkForm => ({ ...EMPTY_FORM, name: "Logo", text: "@kenha", ...over });

describe("watermark form", () => {
  it("starts at the bottom right with 3% margins and a 15% width", () => {
    expect(EMPTY_FORM).toMatchObject({ mode: "anchor", anchor: "bottom_right", marginXPct: 3, marginYPct: 3, widthPct: 15 });
  });

  it("builds a text payload with the placement and an opacity fraction", () => {
    expect(createPayload(form({ name: "  Logo ", opacityPct: 40, anchor: "top_left" }))).toEqual({
      name: "Logo", kind: "text", text: "@kenha", font_size_px: 64, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2, opacity: 0.4,
      placement: { mode: "anchor", anchor: "top_left", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 },
    });
  });

  it("leaves text and font values out of an image payload, and a free placement is a rect", () => {
    const rect = { x: 0.1, y: 0.2, width: 0.3, height: 0.1 };
    expect(createPayload(form({ kind: "image", mode: "free", freeRect: rect }))).toMatchObject({
      kind: "image", text: null, font_size_px: null, font_color: null, outline_color: null, outline_px: null, placement: { mode: "free", rect },
    });
  });

  it("an update carries the revision the user edited and the font flag", () => {
    expect(updatePayload(form(), 7, true)).toMatchObject({ expected_revision: 7, clear_font: true });
  });

  it("reads a stored item back into the form (opacity as a percent)", () => {
    const item = {
      id: "w1", name: "A", kind: "image", text: null, font_size_px: null, font_color: null, outline_color: null, outline_px: null, opacity: 0.35,
      placement: { mode: "anchor", anchor: "center", margin_x_pct: 5, margin_y_pct: 6, width_pct: 20 },
    } as WatermarkLibraryItem;
    expect(formFromItem(item)).toMatchObject({ kind: "image", opacityPct: 35, mode: "anchor", anchor: "center", marginXPct: 5, marginYPct: 6, widthPct: 20 });
  });

  it("needs a name, text for a text watermark and an image for an image watermark", () => {
    expect(validateForm(form({ name: " ", text: "" }), false)).toEqual({ name: true, text: true });
    expect(validateForm(form({ kind: "image" }), false)).toEqual({ image: true });
    expect(validateForm(form({ kind: "image" }), true)).toEqual({});
    expect(validateForm(form(), false)).toEqual({});
  });

  it("previews an anchored watermark with a placement and a free one with its rect only", () => {
    expect(previewWatermark(form({ anchor: "top_right" }), "p").placement).toMatchObject({ mode: "anchor", anchor: "top_right" });
    const free = previewWatermark(form({ mode: "free", freeRect: { x: 0.1, y: 0.2, width: 0.3, height: 0.4 } }), "p");
    expect(free.placement).toBeNull();
    expect(free.rect).toEqual({ x: 0.1, y: 0.2, width: 0.3, height: 0.4 });
  });

  it("resolves the preview in the corner it names, on both fixed frames", () => {
    const w = previewWatermark(form({ kind: "image", anchor: "bottom_right", widthPct: 20 }), "p");
    for (const [outW, outH] of [[1080, 1920], [1920, 1080]] as const) {
      const rect = resolveWatermarkRect(w, outW, outH, { imageSize: { width: 200, height: 100 } });
      expect(rect.x + rect.width).toBeCloseTo(1 - 0.03, 6);
      expect(rect.y + rect.height).toBeCloseTo(1 - 0.03, 6);
      expect(rect.width).toBeCloseTo(0.2, 6);
    }
  });

  it("names a copy with the first free (n)", () => {
    expect(copyName("Logo", ["Logo"])).toBe("Logo (2)");
    expect(copyName("Logo", ["Logo", "Logo (2)", "Logo (3)"])).toBe("Logo (4)");
    expect(copyName("Logo (2)", ["Logo", "Logo (2)"])).toBe("Logo (3)");
    expect(copyName("x".repeat(120), [])).toHaveLength(120);
  });
});
