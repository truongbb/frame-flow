import { describe, expect, it } from "vitest";
import { completeRenderSpec, updateTransform } from "@/features/editor/model";
import { formFromConfig } from "@/features/sources/extraction-form";
import {
  applyBoxes, applyPreset, draftFromServer, presetFromDraft, sameDraft, setupPayload, SUBTITLE_BOX_ID, type SetupDraft,
} from "@/features/sources/video-setup-model";
import type { MaterializePresetResponse, NormalizedRect, Watermark } from "@/lib/api/types";
import { rectChanged } from "@/features/editor/preview/watermark-placement";
import { fx } from "../../support/fixtures";
import {
  hasPlayablePreview,
  rebaseValue,
  specOf,
  specOwner,
} from "@/features/studio/save-model";
import {
  fixtureEditorState,
  fixturePlayablePreview,
  fixturePreview,
} from "../editor/fixtures";

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.15 };

describe("studio save model", () => {
  it("a manifest without playback or geometry is not a playable preview", () => {
    expect(hasPlayablePreview(fixturePreview())).toBe(false);
    expect(hasPlayablePreview(fixturePlayablePreview())).toBe(true);
    expect(hasPlayablePreview(null)).toBe(false);
    expect(hasPlayablePreview(undefined)).toBe(false);
    expect(specOwner(true, fixturePreview())).toBe("setup");
    expect(specOwner(false, fixturePlayablePreview())).toBe("setup");
    expect(specOwner(true, fixturePlayablePreview())).toBe("editor");
  });

  it("rebaseValue keeps the user's changed keys and takes the server for the rest", () => {
    const oldBase = formFromConfig(null);
    const draft = { ...oldBase, sample_fps: 3 };
    const newBase = { ...oldBase, mode: "ocr" as const, region: BOX };
    expect(rebaseValue(draft, oldBase, newBase)).toEqual({
      ...newBase,
      sample_fps: 3,
    });
  });

  it("rebaseValue compares nested values by content, not identity or key order", () => {
    const oldBase = { ...formFromConfig(null), region: { ...BOX } };
    const draft = {
      ...oldBase,
      region: { height: BOX.height, width: BOX.width, y: BOX.y, x: BOX.x },
    };
    const newBase = { ...oldBase, region: { ...BOX, y: 0.7 } };
    expect(rebaseValue(draft, oldBase, newBase).region).toEqual(newBase.region);
  });

  it("specOf applies an editor operation to a bare spec", () => {
    const spec = completeRenderSpec(fixtureEditorState().render_spec);
    expect(
      specOf((d) => updateTransform(d, { mirror: true }))(spec).transform.mirror,
    ).toBe(true);
    expect(spec.transform.mirror).not.toBe(true);
  });
});

// --- the setup draft: placement, applied style fields, library copies (F1) -----------------------

const PLACEMENT = { mode: "anchor" as const, anchor: "bottom_right" as const, margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 };
const RECT: NormalizedRect = { x: 0.8, y: 0.9, width: 0.15, height: 0.08 };
const MARK: Watermark = { id: "w1", kind: "image", text: null, image_artifact_id: "img-1", rect: RECT, opacity: 1, enabled: true, placement: PLACEMENT };
const serverWith = (marks: Watermark[]) => {
  const editor = fixtureEditorState({ project_id: "p1", source_id: "s1" });
  return { ...editor, render_spec: { ...editor.render_spec, watermarks: marks } };
};
const setupDraft = (marks: Watermark[] = []): SetupDraft => draftFromServer(serverWith(marks), fx.sourceDetail());

describe("setup draft", () => {
  it("a placed watermark round-trips from server state to draft and back without being a change", () => {
    const d = setupDraft([MARK]);
    expect(d.render_spec.watermarks[0]!.placement).toEqual(PLACEMENT);
    expect(d.library_style_fields).toEqual([]);
    expect(sameDraft(d, JSON.parse(JSON.stringify(d)))).toBe(true);
    expect(setupPayload(d, serverWith([MARK]), fx.sourceDetail()).render_spec.watermarks![0]!.placement).toEqual(PLACEMENT);
  });
  it("an ownership-only change is a change; the UI-only library id is not", () => {
    const d = setupDraft([MARK]);
    expect(sameDraft(d, { ...d, library_style_fields: ["font_size_px"] })).toBe(false);
    const tagged = { ...d, render_spec: { ...d.render_spec, watermarks: [{ ...MARK, library_id: "lib-1" } as Watermark] } };
    expect(sameDraft(d, tagged)).toBe(true);
  });
  it("the save payload carries the applied fields only when there are some, and never a library id", () => {
    const d = setupDraft([MARK]);
    const editor = serverWith([MARK]);
    expect("library_style_fields" in setupPayload(d, editor, fx.sourceDetail())).toBe(false);
    const tagged = { ...d, library_style_fields: ["primary_color"], render_spec: { ...d.render_spec, watermarks: [{ ...MARK, library_id: "lib-1" } as Watermark] } };
    const payload = setupPayload(tagged, editor, fx.sourceDetail());
    expect(payload.library_style_fields).toEqual(["primary_color"]);
    expect(JSON.stringify(payload)).not.toContain("library_id");
  });
});

describe("applyBoxes and placement", () => {
  const box = (rect: NormalizedRect) => ({ id: "w1", kind: "watermark" as const, label: "", rect });
  const spec = () => ({ ...setupDraft([MARK]).render_spec });

  it("a real change of the rect drops the placement, a no-op keeps it", () => {
    expect(applyBoxes(spec(), [box({ ...RECT, x: 0.5 })]).watermarks[0]!.placement).toBeNull();
    const same = applyBoxes(spec(), [box({ ...RECT })]).watermarks[0]!;
    expect(same.placement).toEqual(PLACEMENT);
    expect(applyBoxes(spec(), [box({ ...RECT, x: RECT.x + 1e-6 })]).watermarks[0]!.placement).toEqual(PLACEMENT);
  });
  it("compares with the resolved rect when the caller has one", () => {
    const resolved = { x: 0.82, y: 0.91, width: 0.15, height: 0.08 };
    const resolve = () => resolved;
    // The stage shows the resolved rect: dragging nothing hands it back unchanged.
    const kept = applyBoxes(spec(), [box(resolved)], undefined, resolve).watermarks[0]!;
    expect(kept.placement).toEqual(PLACEMENT);
    // Unmoved, it keeps its stored rect: the draft does not change when nothing was dragged.
    expect(kept.rect).toEqual(RECT);
    expect(applyBoxes(spec(), [box(RECT)], undefined, resolve).watermarks[0]!.placement).toBeNull();
    expect(rectChanged(resolved, resolved)).toBe(false);
  });
  it("keeps the subtitle box handling", () => {
    const next = applyBoxes(spec(), [{ id: SUBTITLE_BOX_ID, kind: "subtitle", label: "", rect: RECT }, box(RECT)]);
    expect(next.subtitle_box).toEqual(RECT);
  });
});

describe("applying a preset through materialize-preset", () => {
  const preset = () => fx.presetValue({ render_spec_defaults: completeRenderSpec(fixtureEditorState().render_spec) });
  const materialized = (over: Partial<MaterializePresetResponse> = {}): MaterializePresetResponse => ({
    watermarks: [{ ...MARK, id: "m1", image_artifact_id: "proj-img", font_artifact_id: null }],
    subtitle_style: { ...completeRenderSpec(fixtureEditorState().render_spec).subtitle_style, font_size_px: 72, font_artifact_id: "proj-font" },
    ...over,
  });

  it("takes the watermarks (image ones too) and the font from the materialized copy", () => {
    const next = applyPreset(setupDraft(), preset(), undefined, materialized());
    expect(next.render_spec.watermarks).toEqual([expect.objectContaining({ id: "m1", image_artifact_id: "proj-img", placement: PLACEMENT })]);
    expect(next.render_spec.subtitle_style).toMatchObject({ font_size_px: 72, font_artifact_id: "proj-font" });
  });
  it("keeps the video's watermarks when the preset has none", () => {
    const next = applyPreset(setupDraft([MARK]), preset(), undefined, materialized({ watermarks: [] }));
    expect(next.render_spec.watermarks).toEqual([MARK]);
  });
  it("the fields the preset changed are applied fields, not the user's; a preset that changes nothing sets none", () => {
    const next = applyPreset(setupDraft(), preset(), undefined, materialized());
    expect([...next.library_style_fields!].sort()).toEqual(["font_artifact_id", "font_size_px"]);
    const same = materialized({ subtitle_style: setupDraft().render_spec.subtitle_style });
    expect(applyPreset(setupDraft(), preset(), undefined, same).library_style_fields).toEqual([]);
  });
  it("a field the user owns is released even when the preset sets the same value", () => {
    const draft = setupDraft();
    draft.render_spec = { ...draft.render_spec, user_style_fields: ["outline_px"] };
    const same = materialized({ subtitle_style: draft.render_spec.subtitle_style });
    expect(applyPreset(draft, preset(), undefined, same).library_style_fields).toEqual(["outline_px"]);
  });
});

describe("save as preset", () => {
  it("keeps image watermarks and the subtitle font for the engine to move into the library, and no library id", () => {
    const d = setupDraft([{ ...MARK, library_id: "lib-1" } as Watermark, { ...MARK, id: "w2", kind: "text", text: "hi", image_artifact_id: null, font_artifact_id: "f-1" }]);
    d.render_spec = { ...d.render_spec, subtitle_style: { ...d.render_spec.subtitle_style, font_artifact_id: "own-font" } };
    const value = presetFromDraft("P", d, formFromConfig(null));
    expect(value.render_spec_defaults!.watermarks!.map((w) => [w.id, w.image_artifact_id ?? null, w.font_artifact_id ?? null])).toEqual([["w1", "img-1", null], ["w2", null, "f-1"]]);
    expect(value.render_spec_defaults!.subtitle_style!.font_artifact_id).toBe("own-font");
    expect(JSON.stringify(value)).not.toContain("library_id");
  });
});
