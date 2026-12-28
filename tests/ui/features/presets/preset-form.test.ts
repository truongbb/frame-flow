import { beforeEach, describe, expect, it } from "vitest";
import { setActiveLocale } from "@/i18n";
import { autoRunLabel } from "@/features/presets/labels";
import { newPresetValue, serverFieldErrors, setIn, validateAssetFile, validatePresetValue } from "@/features/presets/preset-form";
import { fx } from "../../support/fixtures";
import type { PresetValue } from "@/lib/api/types";

const base = (): PresetValue => ({ ...newPresetValue(), name: "A", extraction_defaults: { ...newPresetValue().extraction_defaults!, mode: "asr" } });
beforeEach(() => setActiveLocale("en"));
describe("preset form", () => {
  it("round-trips an unchanged preset value byte-for-byte", () => {
    const v = fx.presetValue();
    expect(setIn(v, "name", v.name)).toEqual(v);
    expect(JSON.stringify(setIn(v, "fitting.max_speed", v.fitting!.max_speed))).toBe(JSON.stringify(v));
    const changed = setIn(v, "render_spec_defaults.masks.0.blur_radius", 20);
    expect(changed.render_spec_defaults!.masks![0].blur_radius).toBe(20);
    expect(v.render_spec_defaults!.masks![0].blur_radius).toBe(12);
    expect(Array.isArray(changed.render_spec_defaults!.masks)).toBe(true);
  });
  it("starts a new preset with the engine's subtitle weight and box corner defaults", () => {
    expect(newPresetValue().render_spec_defaults!.subtitle_style).toMatchObject({ font_weight: 400, background_shape: "square", background_radius_px: 12 });
  });
  it("validates sample_fps, merge gap and max_speed; an OCR preset no longer needs a region (plan B4.7)", () => {
    const v = { ...newPresetValue(), name: "A", extraction_defaults: { ...newPresetValue().extraction_defaults!, mode: "ocr" as const, region: null, sample_fps: 6 } };
    const e = validatePresetValue({ ...v, fitting: { ...v.fitting!, max_speed: 1.6 } });
    expect(Object.keys(e).sort()).toEqual(["extraction_defaults.sample_fps", "fitting.max_speed"]);
    const outside = validatePresetValue({ ...base(), extraction_defaults: { ...base().extraction_defaults!, region: { x: 0.5, y: 0.5, width: 0.8, height: 0.2 } } });
    expect(Object.keys(outside)).toEqual(["extraction_defaults.region"]);
    const gap = validatePresetValue({ ...base(), extraction_defaults: { ...base().extraction_defaults!, ocr_merge_gap_ms: 1.5 } });
    expect(Object.keys(gap)).toEqual(["extraction_defaults.ocr_merge_gap_ms"]);
    expect(validatePresetValue(base())).toEqual({});
  });
  it("flags duplicate and empty glossary terms", () => {
    const e = validatePresetValue({ ...base(), translation_profile: { ...base().translation_profile!, glossary: { "抖音": "Douyin", "抖音 ": "x", " ": "y", "b": "" } } });
    expect(e["translation_profile.glossary"]).toEqual(expect.arrayContaining(["Duplicate term: 抖音", "Glossary terms cannot be empty", "Enter a Vietnamese term for b"]));
  });
  it("rejects an image watermark without an asset and a text watermark without text", () => {
    const v = base();
    const wm = { rect: { x: 0, y: 0, width: 0.1, height: 0.1 }, opacity: 1, enabled: true };
    const e = validatePresetValue(setIn(v, "render_spec_defaults.watermarks", [
      { ...wm, id: "w1", kind: "image", image_artifact_id: null, text: null }, { ...wm, id: "w2", kind: "text", text: " ", image_artifact_id: null }, { ...wm, id: "w3", kind: "text", text: "ok", opacity: 1.2 },
    ]));
    expect(Object.keys(e).sort()).toEqual(["render_spec_defaults.watermarks.0.image_artifact_id", "render_spec_defaults.watermarks.1.text", "render_spec_defaults.watermarks.2.opacity"]);
  });
  it("validateAssetFile accepts PNG/JPEG/WebP up to 20 MB and rejects SVG and oversize", () => {
    const file = (name: string, type: string, size = 10) => new File([new Uint8Array(size)], name, { type });
    expect(validateAssetFile("watermark", file("a.png", "image/png"))).toBeNull();
    expect(validateAssetFile("watermark", file("a.jpg", "image/jpeg"))).toBeNull();
    expect(validateAssetFile("watermark", file("a.webp", "image/webp", 20 * 1024 * 1024))).toBeNull();
    expect(validateAssetFile("watermark", file("a.svg", "image/svg+xml"))).not.toBeNull();
    expect(validateAssetFile("watermark", file("a.png", "image/png", 20 * 1024 * 1024 + 1))).not.toBeNull();
    expect(validateAssetFile("font", file("f.TTC", ""))).toBeNull();
    expect(validateAssetFile("font", file("f.woff", ""))).not.toBeNull();
  });
  it("serverFieldErrors strips body prefixes", () => {
    expect(serverFieldErrors({ "body.value.fitting.max_speed": ["too high"] })).toEqual({ "fitting.max_speed": ["too high"] });
    expect(serverFieldErrors({ "body.name": ["x"] })).toEqual({ name: ["x"] });
  });
  it("newPresetValue defaults match the canonical defaults", () => {
    const v = newPresetValue();
    expect(v.extraction_defaults).toMatchObject({ sample_fps: 2, ocr_merge_gap_ms: 750 });
    expect(v.fitting!.max_speed).toBe(1.2);
    expect(v.auto_run_until).toBe("preview_rendered");
    expect(v.render_spec_defaults).toEqual(fx.defaultRenderSpec());
  });
});

describe("auto-run labels", () => {
  it("shows an unknown auto-run stop as received, not a raw message key", () => {
    expect(autoRunLabel("translated" as never)).toBe("translated");
    expect(autoRunLabel("voiced")).not.toMatch(/^presets\./);
  });
});
