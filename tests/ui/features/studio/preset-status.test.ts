import { describe, expect, it } from "vitest";
import { completeRenderSpec } from "@/features/editor/model";
import { formFromConfig, type ExtractionFormValue } from "@/features/sources/extraction-form";
import {
  chipState, differingCount, missingPresetModels, presetGroups, type PresetGroupsInput,
} from "@/features/studio/preset-status";
import type { LocalizationSettings, ModelState, Preset } from "@/lib/api/types";
import { fx } from "../../support/fixtures";

const VOICE_SHA = "sha-lib-1";
const ocr = (over: Partial<ModelState> = {}): ModelState => fx.model({ model_id: "ocr-a", area: "ocr", default: true, status: "installed", ...over });
const asr = (over: Partial<ModelState> = {}): ModelState => fx.model({ model_id: "asr-a", area: "asr", default: true, status: "installed", ...over });
const MODELS = [ocr(), asr()];

function presetWith(over: Parameters<typeof fx.preset>[0] = {}): Preset {
  return fx.preset({
    id: "pr1", name: "Kênh A", revision: 2,
    extraction_defaults: { mode: "ocr", sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: "ocr-a", asr_model_id: null },
    voice: { provider: "tts-test", model: "default", voice_id: "v", reference_asset_id: "lib-1" },
    ...over,
  });
}

/** A video that was just set up from `preset`: every value the chip compares equals the preset's. */
function freshFrom(preset: Preset, models = MODELS): PresetGroupsInput {
  const d = preset.extraction_defaults!;
  const extraction: ExtractionFormValue = {
    ...formFromConfig(null), mode: d.mode, sample_fps: d.sample_fps, ocr_merge_gap_ms: d.ocr_merge_gap_ms,
    ocr_model_id: d.ocr_model_id ?? null, asr_model_id: d.asr_model_id ?? null,
  };
  const localization: LocalizationSettings = {
    voice: { ...preset.voice!, reference_sha256: VOICE_SHA },
    translation_profile: preset.translation_profile!,
    fitting: preset.fitting!,
  };
  return {
    preset, models, extraction, localization,
    spec: completeRenderSpec(preset.render_spec_defaults ?? {}),
    voiceSha256: VOICE_SHA, hasPendingReference: false, pendingLibraryVoiceId: null, presetVoiceSha256: VOICE_SHA,
  };
}
const statuses = (i: PresetGroupsInput) => Object.fromEntries(Object.entries(presetGroups(i)).map(([g, r]) => [g, r.status]));
const ALL_SAME = { style: "same", extraction: "same", voice: "same", fitting: "same", audio: "same" };

describe("presetGroups", () => {
  it("fresh video from preset → all same", () => {
    const i = freshFrom(presetWith());
    expect(statuses(i)).toEqual(ALL_SAME);
    expect(differingCount(presetGroups(i))).toBe(0);
  });

  it("font_size_px change alone stays same, a colour change differs", () => {
    const i = freshFrom(presetWith());
    const style = { ...i.spec.subtitle_style, font_size_px: i.spec.subtitle_style.font_size_px + 10, font_artifact_id: "font-1" };
    expect(statuses({ ...i, spec: { ...i.spec, subtitle_style: style } }).style).toBe("same");
    expect(statuses({ ...i, spec: { ...i.spec, subtitle_style: { ...style, primary_color: "#FF0000FF" } } }).style).toBe("differs");
  });

  it("null model in preset equals default model", () => {
    const preset = presetWith({ extraction_defaults: { mode: "ocr", sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: null, asr_model_id: null } });
    const i = freshFrom(preset);
    expect(statuses({ ...i, extraction: { ...i.extraction, ocr_model_id: "ocr-a" } }).extraction).toBe("same");
    expect(statuses({ ...i, extraction: { ...i.extraction, ocr_model_id: null } }).extraction).toBe("same");
    const other = [ocr({ model_id: "ocr-b", default: false }), ...MODELS];
    expect(statuses({ ...i, models: other, extraction: { ...i.extraction, ocr_model_id: "ocr-b" } }).extraction).toBe("differs");
  });

  it("ocr model ignored in asr mode", () => {
    const preset = presetWith({ extraction_defaults: { mode: "asr", sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: "ocr-a", asr_model_id: "asr-a" } });
    const i = freshFrom(preset);
    expect(statuses({ ...i, extraction: { ...i.extraction, ocr_model_id: "something-else" } }).extraction).toBe("same");
    expect(statuses({ ...i, extraction: { ...i.extraction, asr_model_id: "something-else" } }).extraction).toBe("differs");
  });

  it("capture settings and mode differ", () => {
    const i = freshFrom(presetWith());
    expect(statuses({ ...i, extraction: { ...i.extraction, sample_fps: 3 } }).extraction).toBe("differs");
    expect(statuses({ ...i, extraction: { ...i.extraction, ocr_merge_gap_ms: 100 } }).extraction).toBe("differs");
    expect(statuses({ ...i, extraction: { ...i.extraction, mode: "asr" } }).extraction).toBe("differs");
  });

  it("a preset model that is not installed differs with its reason", () => {
    const preset = presetWith({ extraction_defaults: { mode: "ocr", sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: "ocr-new", asr_model_id: null } });
    const models = [ocr({ model_id: "ocr-new", default: false, status: "not_installed" }), ...MODELS];
    const i = freshFrom(preset, models);
    const groups = presetGroups({ ...i, extraction: { ...i.extraction, ocr_model_id: "ocr-a" } });
    expect(groups.extraction).toEqual({ status: "differs", reason: "modelNotInstalled" });
    expect(missingPresetModels(preset, models)).toEqual([{ area: "ocr", model_id: "ocr-new" }]);
    expect(missingPresetModels(preset, MODELS.concat(ocr({ model_id: "ocr-new", default: false })))).toEqual([]);
  });

  it("a preset on the default model names it when it is not installed", () => {
    const preset = presetWith({ extraction_defaults: { mode: "asr", sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: null, asr_model_id: null } });
    expect(missingPresetModels(preset, [ocr(), asr({ status: "not_installed" })])).toEqual([{ area: "asr", model_id: "asr-a" }]);
    expect(missingPresetModels(preset, MODELS)).toEqual([]);
  });

  it("an unreadable voice library is unknown, not a difference", () => {
    const i = { ...freshFrom(presetWith()), presetVoiceSha256: undefined };
    expect(presetGroups(i).voice.status).toBe("unknown");
    expect(differingCount(presetGroups(i))).toBe(0);
    // A video without any voice lacks the preset's, whatever the library holds.
    expect(statuses({ ...i, voiceSha256: null }).voice).toBe("differs");
    // A waiting library pick is compared by its id, which needs no library.
    expect(statuses({ ...i, hasPendingReference: true, pendingLibraryVoiceId: "lib-1" }).voice).toBe("same");
  });

  it("unsaved library pick of the preset voice → voice same", () => {
    const i = freshFrom(presetWith());
    const waiting = { ...i, voiceSha256: "other", hasPendingReference: true, pendingLibraryVoiceId: "lib-1" };
    expect(statuses(waiting).voice).toBe("same");
    expect(statuses({ ...waiting, pendingLibraryVoiceId: "lib-2" }).voice).toBe("differs");
  });

  it("uploaded file outside library → voice differs", () => {
    const i = freshFrom(presetWith());
    expect(statuses({ ...i, hasPendingReference: true, pendingLibraryVoiceId: null }).voice).toBe("differs");
  });

  it("saved voice is compared by sha256 alone", () => {
    const i = freshFrom(presetWith());
    expect(statuses({ ...i, voiceSha256: "different" }).voice).toBe("differs");
    expect(statuses({ ...i, voiceSha256: null }).voice).toBe("differs");
    // The transcript is not compared.
    expect(statuses({ ...i, localization: { ...i.localization!, voice: { ...i.localization!.voice, reference_text: "edited" } } }).voice).toBe("same");
  });

  it("preset without voice → presetHasNoVoice, not counted", () => {
    const preset = presetWith({ voice: { provider: "tts-test", model: "default", voice_id: "v", reference_asset_id: null } });
    const groups = presetGroups({ ...freshFrom(preset), voiceSha256: null });
    expect(groups.voice.status).toBe("presetHasNoVoice");
    expect(differingCount(groups)).toBe(0);
  });

  it("translation glossary and fitting differ; voice.provider is not compared", () => {
    const i = freshFrom(presetWith());
    const loc = i.localization!;
    expect(statuses({ ...i, localization: { ...loc, fitting: { ...loc.fitting, max_speed: 9 } } }).fitting).toBe("differs");
    expect(statuses({ ...i, localization: { ...loc, fitting: { ...loc.fitting, auto_shorten: !loc.fitting.auto_shorten } } }).fitting).toBe("differs");
    expect(statuses({ ...i, localization: { ...loc, translation_profile: { ...loc.translation_profile, glossary: { a: "b" } } } }).fitting).toBe("differs");
    expect(statuses({ ...i, localization: null }).fitting).toBe("differs");
    expect(statuses({ ...i, localization: { ...loc, voice: { ...loc.voice, provider: "other-engine" } } })).toEqual(ALL_SAME);
  });

  it("added music is the video's own, not a difference", () => {
    const i = freshFrom(presetWith());
    expect(statuses({ ...i, spec: { ...i.spec, audio: { ...i.spec.audio, music_artifact_id: "song", music_volume: 0.8 } } }).audio).toBe("same");
  });
  it("audio mix differs", () => {
    const i = freshFrom(presetWith());
    expect(statuses({ ...i, spec: { ...i.spec, audio: { ...i.spec.audio, voice_volume: 0.3 } } }).audio).toBe("differs");
  });

  it("partial preset JSON normalized → no false differs", () => {
    // The preset stores only what it changes; the video's draft is always complete.
    const preset = presetWith({ render_spec_defaults: { audio: { original_volume: 1, voice_volume: 1, music_mode: "original", vocals_volume: 0.15 } } });
    const i = freshFrom(preset);
    expect(i.spec.subtitle_style).toBeDefined();
    expect(statuses(i)).toEqual(ALL_SAME);
    expect(statuses({ ...i, spec: completeRenderSpec({}) })).toEqual(ALL_SAME);
  });
});

describe("chipState", () => {
  const preset = presetWith();
  it("none, loading, deleted", () => {
    expect(chipState({ preset_id: null, preset_revision: null }, null)).toBe("none");
    expect(chipState({ preset_id: "pr1", preset_revision: 2 }, null)).toBe("loading");
    expect(chipState({ preset_id: "pr1", preset_revision: 2 }, "missing")).toBe("deleted");
  });
  it("name, differing count and outdated", () => {
    const groups = presetGroups({ ...freshFrom(preset), voiceSha256: "x", extraction: { ...freshFrom(preset).extraction, sample_fps: 4 } });
    expect(chipState({ preset_id: "pr1", preset_revision: 2 }, preset, groups)).toEqual({ name: "Kênh A", differs: 2, outdated: false });
    expect(chipState({ preset_id: "pr1", preset_revision: 1 }, preset)).toEqual({ name: "Kênh A", differs: 0, outdated: true });
  });
});
