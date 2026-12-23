import { describe, expect, it } from "vitest";
import { completeRenderSpec, updateTransform } from "@/features/editor/model";
import { formFromConfig } from "@/features/sources/extraction-form";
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
