import { beforeEach, describe, expect, it } from "vitest";
import { setActiveLocale } from "@/i18n";
import { autoRunLabel } from "@/features/presets/labels";
import {
  effectiveSlots, inlineSlot, libraryAdded, libraryWatermark, moveSlot, newPresetValue, serverFieldErrors, setIn, slotEnabled, validateAssetFile,
  validatePresetValue, valueOf,
} from "@/features/presets/preset-form";
import { fx } from "../../support/fixtures";
import type { PresetValue, Watermark, WatermarkLibraryItem } from "@/lib/api/types";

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

const wm = (id: string, over: Partial<Watermark> = {}): Watermark =>
  ({ id, kind: "text", text: id, rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.1 }, opacity: 1, enabled: true, ...over });
const libItem = (over: Partial<WatermarkLibraryItem> = {}): WatermarkLibraryItem => ({
  id: "lib1", name: "Logo", kind: "text", text: "@kenh", font_size_px: 40, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2, opacity: 0.7,
  placement: { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 },
  image_sha256: null, font_sha256: null, revision: 1, created_at: "", updated_at: "", created_by_preset_id: null, used_by: [], ...over,
});

describe("watermark slots in the preset form", () => {
  it("derives one inline slot per watermark of a legacy preset, in order, and clears the inline list", () => {
    const legacy = fx.preset({ render_spec_defaults: { watermarks: [wm("a"), wm("b", { enabled: false })] } });
    expect(legacy.watermark_slots ?? null).toBeNull();
    const form = valueOf(legacy);
    expect(form.watermark_slots.map((s) => [s.slot_id, s.source, s.enabled, s.inline?.id])).toEqual([["a", "inline", true, "a"], ["b", "inline", true, "b"]]);
    expect(form.watermark_slots[1].inline).toMatchObject({ enabled: false, text: "b" });
    expect(form.render_spec_defaults.watermarks).toEqual([]);
    expect(effectiveSlots(legacy).map((s) => s.slot_id)).toEqual(["a", "b"]);
  });
  it("keeps stored slots and the subtitle style id as they are", () => {
    const slots = [{ slot_id: "s1", source: "library" as const, library_id: "lib1", enabled: false }, inlineSlot(wm("x"))];
    const form = valueOf(fx.preset({ watermark_slots: slots, subtitle_style_id: "st1", render_spec_defaults: { watermarks: [] } }));
    expect(form.watermark_slots).toEqual(slots);
    expect(form.subtitle_style_id).toBe("st1");
  });
  it("a preset with no watermarks gets an empty slot list and no style", () => {
    const form = valueOf(fx.preset({ render_spec_defaults: { watermarks: [] } }));
    expect(form.watermark_slots).toEqual([]);
    expect(form.subtitle_style_id).toBeNull();
    expect(newPresetValue().watermark_slots).toEqual([]);
  });
  it("adds a library item twice as two slots with their own ids", () => {
    const once = libraryAdded([], ["lib1", "lib1"]);
    expect(once.map((s) => s.library_id)).toEqual(["lib1", "lib1"]);
    expect(new Set(once.map((s) => s.slot_id)).size).toBe(2);
    expect(once.every((s) => s.source === "library" && s.enabled && s.inline == null)).toBe(true);
  });
  it("moves a slot and ignores a move off the ends", () => {
    const slots = ["a", "b", "c"].map((id) => inlineSlot(wm(id)));
    expect(moveSlot(slots, 2, 1).map((s) => s.slot_id)).toEqual(["a", "c", "b"]);
    expect(moveSlot(slots, 0, -1)).toBe(slots);
    expect(moveSlot(slots, 2, 3)).toBe(slots);
  });
  it("an inline slot is on only while the slot and its watermark are", () => {
    expect(slotEnabled({ ...inlineSlot(wm("a", { enabled: false })) })).toBe(false);
    expect(slotEnabled({ ...inlineSlot(wm("a")), enabled: false })).toBe(false);
    expect(slotEnabled(inlineSlot(wm("a")))).toBe(true);
  });
  it("turns a library item into a watermark: an anchor stays a placement, a free place becomes the rect", () => {
    const anchored = libraryWatermark(libItem(), "s1", true);
    expect(anchored).toMatchObject({ id: "s1", kind: "text", text: "@kenh", font_size_px: 40, opacity: 0.7, enabled: true, placement: { anchor: "bottom_right" } });
    const free = libraryWatermark(libItem({ placement: { mode: "free", rect: { x: 0.5, y: 0.6, width: 0.2, height: 0.1 } } }), "s2", false);
    expect(free.placement ?? null).toBeNull();
    expect(free.rect).toEqual({ x: 0.5, y: 0.6, width: 0.2, height: 0.1 });
    expect(free.enabled).toBe(false);
  });
  it("validates inline slots, not library ones", () => {
    const slots = [inlineSlot(wm("a", { text: " " })), { slot_id: "s", source: "library" as const, library_id: "lib1", enabled: true }, inlineSlot(wm("c", { opacity: 2 }))];
    const e = validatePresetValue({ ...base(), watermark_slots: slots });
    expect(Object.keys(e).sort()).toEqual(["watermark_slots.0.inline.text", "watermark_slots.2.inline.opacity"]);
  });
});
