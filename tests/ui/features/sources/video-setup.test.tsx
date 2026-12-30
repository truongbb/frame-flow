import { describe, expect, it } from "vitest";
import {
  SUBTITLE_BOX_ID, applyBoxes, fontSizeForBox, applyPreset, boxesFromSpec, linkSubtitleMask, presetFromDraft, sameDraft, setupErrors,
  type SetupDraft,
} from "@/features/sources/video-setup-model";
import { formFromConfig } from "@/features/sources/extraction-form";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { setActiveLocale } from "@/i18n";
import { vi } from "@/i18n/vi";
import { fx } from "../../support/fixtures";
import { fixtureEditorState } from "../editor/fixtures";

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.12 };
let n = 0;
const ids = () => `id-${++n}`;
const baseSpec = () => structuredClone(DEFAULT_RENDER_SPEC);
const draftWith = (o: Partial<SetupDraft> = {}): SetupDraft => ({
  render_spec: baseSpec(), localization_settings: fixtureEditorState().localization_settings ?? null, extraction_mode: "ocr", library_style_fields: [], ...o,
});

describe("video setup model", () => {
  it("links one blur mask to the subtitle box, moves it and removes it with the box", () => {
    const spec = linkSubtitleMask({ ...baseSpec(), subtitle_box: BOX }, ids);
    expect(spec.subtitle_box_mask_id).toBeTruthy();
    expect(spec.masks).toEqual([expect.objectContaining({ id: spec.subtitle_box_mask_id, mode: "blur", rect: BOX })]);
    // The linked mask is the subtitle box, not a logo box.
    expect(boxesFromSpec(spec).map((b) => b.kind)).toEqual(["subtitle"]);
    const moved = applyBoxes(spec, [{ id: SUBTITLE_BOX_ID, kind: "subtitle", label: "", rect: { ...BOX, y: 0.1 } }], ids);
    expect(moved.masks[0]).toMatchObject({ id: spec.subtitle_box_mask_id, rect: { y: 0.1 } });
    const removed = applyBoxes(moved, [], ids);
    expect(removed).toMatchObject({ subtitle_box: null, subtitle_box_mask_id: null, masks: [] });
  });
  it("keeps logo masks and watermarks as separate boxes", () => {
    const spec = applyBoxes(baseSpec(), [
      { id: "logo", kind: "logo", label: "", rect: { x: 0, y: 0, width: 0.2, height: 0.1 } },
      { id: "wm", kind: "watermark", label: "", rect: { x: 0.7, y: 0, width: 0.3, height: 0.1 } },
    ], ids);
    expect(spec.masks).toEqual([expect.objectContaining({ id: "logo", mode: "blur" })]);
    expect(spec.watermarks).toEqual([expect.objectContaining({ id: "wm", kind: "text", text: "Watermark" })]);
    expect(boxesFromSpec(spec).map((b) => b.kind)).toEqual(["logo", "watermark"]);
  });
  it("labels the boxes in the active language", () => {
    const spec = applyBoxes({ ...baseSpec(), subtitle_box: BOX }, [
      { id: SUBTITLE_BOX_ID, kind: "subtitle", label: "", rect: BOX },
      { id: "logo", kind: "logo", label: "", rect: { x: 0, y: 0, width: 0.2, height: 0.1 } },
    ], ids);
    const labels = () => boxesFromSpec(spec).map((b) => b.label);
    expect(labels()).toEqual(["Subtitle box", "Logo box 1"]);
    setActiveLocale("vi");
    try { expect(labels()).toEqual([vi.studio.stage.boxes.subtitle, vi.studio.regions.logoN.replace("{n}", "1")]); } finally { setActiveLocale("en"); }
  });
  it("requires the subtitle box for OCR only and compares drafts by value", () => {
    expect(setupErrors(draftWith())).toEqual(["studio.errors.boxRequired"]);
    expect(setupErrors(draftWith({ render_spec: { ...baseSpec(), subtitle_box: { x: 0.1, y: 0.8, width: 0.005, height: 0.1 } } }))).toEqual(["studio.errors.boxTooSmall"]);
    expect(setupErrors(draftWith({ extraction_mode: "asr" }))).toEqual([]);
    const a = draftWith();
    const b = JSON.parse(JSON.stringify({ extraction_mode: a.extraction_mode, localization_settings: a.localization_settings, render_spec: a.render_spec })) as SetupDraft;
    expect(sameDraft(a, b)).toBe(true);
  });
  it("applies a preset without boxes over everything but the boxes, keeping the source reference voice", () => {
    const current = draftWith({ render_spec: linkSubtitleMask({ ...baseSpec(), subtitle_box: BOX }, ids) });
    current.localization_settings = { ...current.localization_settings!, voice: { ...current.localization_settings!.voice,
      reference_artifact_id: "ref-1", reference_sha256: "a".repeat(64), reference_text: "xin chào" } };
    const preset = fx.presetValue({
      extraction_defaults: { ...fx.presetValue().extraction_defaults!, region: null },
      render_spec_defaults: { ...baseSpec(), subtitle_style: { ...baseSpec().subtitle_style, font_size_px: 70 } },
    });
    const next = applyPreset(current, preset, ids);
    expect(next.render_spec.subtitle_style.font_size_px).toBe(70);
    expect(next.render_spec.subtitle_box).toEqual(BOX);
    expect(next.render_spec.subtitle_box_mask_id).toBe(current.render_spec.subtitle_box_mask_id);
    expect(next.localization_settings?.voice).toMatchObject({ reference_asset_id: null, reference_artifact_id: "ref-1" });
  });
  it("applies an older region-only preset's OCR region as the subtitle box and keeps the logo boxes", () => {
    const logo = { id: "logo", rect: { x: 0, y: 0, width: 0.2, height: 0.1 }, mode: "blur" as const, blur_radius: 12, fill_rgba: null, enabled: true };
    const current = draftWith({ render_spec: { ...baseSpec(), masks: [logo] } });
    const region = { x: 0.05, y: 0.85, width: 0.9, height: 0.1 };
    const preset = fx.presetValue({ extraction_defaults: { ...fx.presetValue().extraction_defaults!, mode: "ocr", region }, render_spec_defaults: baseSpec() });
    const next = applyPreset(current, preset, ids);
    expect(next.render_spec.subtitle_box).toEqual(region);
    expect(next.render_spec.masks).toEqual([logo, expect.objectContaining({ id: next.render_spec.subtitle_box_mask_id, rect: region })]);
    expect(setupErrors(next)).toEqual([]);
  });
  it("keeps the trim and added music with their video, out of presets; zoom travels", () => {
    const spec = baseSpec();
    const own = { ...spec, transform: { ...spec.transform, zoom: 2, trim_start_ms: 1_000, trim_end_ms: 5_000 },
      audio: { ...spec.audio, music_artifact_id: "song", music_name: "a.mp3", music_volume: 0.8 } };
    const saved = presetFromDraft("P", draftWith({ render_spec: own }), formFromConfig(null)).render_spec_defaults!;
    expect(saved.transform).toMatchObject({ zoom: 2, trim_start_ms: 0, trim_end_ms: null });
    expect(saved.audio).toMatchObject({ music_artifact_id: null, music_name: null });
    const preset = fx.presetValue({ render_spec_defaults: { ...baseSpec(), transform: { ...spec.transform, zoom: 1.2 } } });
    const next = applyPreset(draftWith({ render_spec: own }), preset, ids).render_spec;
    expect(next.transform).toMatchObject({ zoom: 1.2, trim_start_ms: 1_000, trim_end_ms: 5_000 });
    expect(next.audio).toMatchObject({ music_artifact_id: "song", music_name: "a.mp3", music_volume: 0.8 });
  });
  it("saves a preset that points at the video's library voice, or at none", () => {
    const draft = draftWith();
    const detail = fx.sourceDetail();
    const capture = formFromConfig(detail.extraction_config ?? null);
    expect(presetFromDraft("P", draft, capture).voice?.reference_asset_id).toBeNull();
    expect(presetFromDraft("P", draft, capture, "lib-1").voice).toMatchObject({ reference_asset_id: "lib-1", reference_sha256: null, reference_text: null });
  });
  it("derives a font size from the box height", () => {
    expect(fontSizeForBox(130)).toBe(52);
    expect(fontSizeForBox(10)).toBe(16);
    expect(fontSizeForBox(1000)).toBe(120);
  });
  it("saves a preset with its boxes and no project-only references", () => {
    const draft = draftWith({ render_spec: linkSubtitleMask({ ...baseSpec(), subtitle_box: BOX }, ids) });
    const value = presetFromDraft("Channel A", draft, formFromConfig(null));
    expect(value.extraction_defaults).toMatchObject({ mode: "ocr", region: BOX });
    expect(value.render_spec_defaults?.subtitle_box).toEqual(BOX);
    expect(value.voice).toMatchObject({ reference_artifact_id: null, reference_asset_id: null });
  });
});
