import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { Preset, PresetValue, SubtitleStyleLibraryItem } from "@/lib/api/types";
import type { MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState } from "../editor/fixtures";
import { renderStudio, studioApi } from "./support";

beforeEach(() => {
  localStorage.clear();
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();
});

const MODELS = [fx.model({ model_id: "ocr-a", area: "ocr", default: true, status: "installed" }), fx.model({ model_id: "asr-a", area: "asr", default: true, status: "installed" })];
const editor = fixtureEditorState();

/** A preset equal to what a fresh video of the studio fixture holds (no voice clip, so the voice row stays out of the way). */
function matching(over: Partial<Preset> = {}): Preset {
  const preset = fx.preset({
    id: "pr1", name: "Kênh A", revision: 2,
    extraction_defaults: { mode: "ocr", region: null, sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: null, asr_model_id: null },
  });
  // fx.preset deep-merges its overrides onto a full preset, so whole sections are set here instead.
  preset.render_spec_defaults = editor.render_spec;
  preset.voice = { ...editor.localization_settings!.voice };
  preset.translation_profile = editor.localization_settings!.translation_profile;
  preset.fitting = editor.localization_settings!.fitting;
  return { ...preset, ...over };
}

function api(preset: Preset | null, source: { preset_id: string | null; preset_revision: number | null } = { preset_id: "pr1", preset_revision: 2 }): MockApi {
  return studioApi({ detail: { source } }).on("GET", "/models", { models: MODELS }).on("GET", "/presets", preset ? [preset] : [])
    // Applying a preset first copies its watermarks and style into the project; these presets have none of their own to copy.
    .on("POST", "/sources/s1/materialize-preset", { watermarks: [], subtitle_style: editor.render_spec.subtitle_style });
}

const chip = (name: string | RegExp) => screen.findByRole("button", { name });
async function open(user: UserEvent, name: string | RegExp) {
  await user.click(await chip(name));
  return within(await screen.findByRole("dialog"));
}

describe("preset chip", () => {
  it('says "No preset" for a video without one', async () => {
    renderStudio({ api: api(null, { preset_id: null, preset_revision: null }) });
    expect(await chip("No preset")).toBeInTheDocument();
  });

  it("names the preset and counts nothing while every group is the same", async () => {
    renderStudio({ api: api(matching()) });
    const button = await chip("Preset: Kênh A");
    expect(button).toHaveTextContent(/^Preset: Kênh A$/);
    expect(screen.queryByText(/differ/)).toBeNull();
  });

  it('counts the groups that differ: "Preset: X · 2 items differ"', async () => {
    const preset = matching({ fitting: { max_speed: 1.9, allow_gap_borrow: false, auto_shorten: true } });
    preset.render_spec_defaults = { ...editor.render_spec, audio: { ...editor.render_spec.audio!, voice_volume: 0.2 } };
    renderStudio({ api: api(preset) });
    expect(await chip("Preset: Kênh A · 2 items differ")).toBeInTheDocument();
  });

  it("marks a preset edited after it was applied", async () => {
    renderStudio({ api: api(matching({ revision: 3 })) });
    const button = await chip(/^Preset: Kênh A/);
    await waitFor(() => expect(within(button).getByText("Preset was edited after it was applied")).toBeInTheDocument());
  });

  it("does not mark a preset that is as old as the applied one", async () => {
    renderStudio({ api: api(matching({ revision: 2 })) });
    await chip("Preset: Kênh A");
    expect(screen.queryByText("Preset was edited after it was applied")).toBeNull();
  });

  it('says "Preset was deleted" when the library has no such preset', async () => {
    renderStudio({ api: api(null) });
    expect(await chip("Preset was deleted")).toBeInTheDocument();
  });

  it("lists every group with its status, each row jumps to its panel", async () => {
    const preset = matching({ fitting: { max_speed: 1.9, allow_gap_borrow: true, auto_shorten: true } });
    const { user } = renderStudio({ api: api(preset) });
    const popover = await open(user, /^Preset: Kênh A/);
    for (const group of ["Subtitle capture (OCR/ASR)", "Reference voice", "Translation and speaking speed", "Audio mix"]) {
      expect(popover.getByText(group)).toBeInTheDocument();
    }
    expect(popover.getAllByText("Text style")).toHaveLength(2); // the row, and the panel its button opens
    expect(popover.getAllByText("Differs from preset")).toHaveLength(1);
    expect(popover.getByText("Preset has no voice")).toBeInTheDocument();
    expect(popover.getByText(/Not compared: subtitle box/)).toBeInTheDocument();
    await user.click(popover.getByRole("button", { name: "Open the panel for Text style" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByLabelText("Subtitle size (px)")).toBeInTheDocument();
  });

  it("hides Re-apply when all groups are the same and the preset is not outdated", async () => {
    const { user } = renderStudio({ api: api(matching()) });
    const popover = await open(user, "Preset: Kênh A");
    expect(popover.queryByRole("button", { name: "Re-apply preset" })).toBeNull();
    expect(popover.getByRole("button", { name: "Apply another preset…" })).toBeInTheDocument();
    expect(popover.getByRole("button", { name: "Save as preset…" })).toBeInTheDocument();
  });

  it("shows Re-apply when a group differs, and re-applying records the preset on the next Save", async () => {
    const preset = matching({ fitting: { max_speed: 1.9, allow_gap_borrow: true, auto_shorten: true } });
    const a = api(preset).on("GET", "/presets/pr1", preset).on("PUT", "/sources/s1/applied-preset", (b) => b);
    const { user } = renderStudio({ api: a });
    const popover = await open(user, /^Preset: Kênh A · 1 item differs/);
    await user.click(popover.getByRole("button", { name: "Re-apply preset" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // The values now follow the preset, and the record waits for Save.
    expect(await chip("Preset: Kênh A")).toBeInTheDocument();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  });

  it("says what a preset does not fill in even for a video without one", async () => {
    const { user } = renderStudio({ api: api(null, { preset_id: null, preset_revision: null }) });
    const popover = await open(user, "No preset");
    expect(popover.getByText(/^Only applied when creating a batch/)).toBeInTheDocument();
    expect(popover.queryByText(/Not compared: subtitle box/)).toBeNull();
  });

  it("shows why the capture row differs when the preset's model is not installed", async () => {
    const preset = matching({ extraction_defaults: { mode: "ocr", region: null, sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: "ocr-new", asr_model_id: null } });
    const a = studioApi({ detail: { source: { preset_id: "pr1", preset_revision: 2 } } })
      .on("GET", "/models", { models: [...MODELS, fx.model({ model_id: "ocr-new", area: "ocr", default: false, status: "not_installed" })] })
      .on("GET", "/presets", [preset]);
    const { user } = renderStudio({ api: a });
    const popover = await open(user, /^Preset: Kênh A/);
    expect(popover.getByText("The preset's model is not installed.")).toBeInTheDocument();
  });

  it("the Apply dialog says when the preset's model is not installed and the video keeps its own", async () => {
    const preset = matching({ extraction_defaults: { mode: "ocr", region: null, sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: "ocr-new", asr_model_id: null } });
    const a = studioApi()
      .on("GET", "/models", { models: [...MODELS, fx.model({ model_id: "ocr-new", area: "ocr", default: false, status: "not_installed" })] })
      .on("GET", "/presets", [preset]);
    const { user } = renderStudio({ api: a });
    await user.click((await open(user, "No preset")).getByRole("button", { name: "Apply preset…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Apply a preset" }));
    await user.selectOptions(await dialog.findByRole("combobox", { name: "Preset" }), "Kênh A");
    expect(dialog.getByText("The preset's model ocr-new is not installed, so the video keeps its current model or capture mode.")).toBeInTheDocument();
  });

  it("does not count the voice while the library cannot be read, and reads it again when opened", async () => {
    const preset = matching({ voice: { ...matching().voice!, reference_asset_id: "lib-1" } });
    const video = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, reference_artifact_id: "art-1", reference_sha256: "sha-1", reference_text: "xin chào" } };
    const a = studioApi({ editor: { localization_settings: video }, detail: { source: { preset_id: "pr1", preset_revision: 2 } } })
      .on("GET", "/models", { models: MODELS }).on("GET", "/presets", [preset]).fail("GET", "/voices", { status: 500, code: "INTERNAL_ERROR", message: "down" });
    const { user } = renderStudio({ api: a });
    await waitFor(() => expect(a.calls.some((c) => c.path === "/voices")).toBe(true));
    expect(await chip("Preset: Kênh A")).toBeInTheDocument();
    const reads = a.calls.filter((c) => c.path === "/voices").length;
    const popover = await open(user, "Preset: Kênh A");
    expect(await popover.findByText("Voice library not loaded")).toBeInTheDocument();
    expect(popover.queryByRole("button", { name: "Re-apply preset" })).toBeNull();
    await waitFor(() => expect(a.calls.filter((c) => c.path === "/voices").length).toBeGreaterThan(reads));
  });

  it("cannot start applying another preset while one is being re-applied", async () => {
    const preset = matching({ extraction_defaults: { mode: "ocr", region: null, sample_fps: 4, ocr_merge_gap_ms: 750, ocr_model_id: null, asr_model_id: null } });
    const a = api(preset);
    const reading = a.defer("GET", "/presets/pr1");
    const { user } = renderStudio({ api: a });
    const popover = await open(user, /^Preset: Kênh A · 1 item differs/);
    await user.click(popover.getByRole("button", { name: "Re-apply preset" }));
    expect(popover.getByRole("button", { name: "Apply another preset…" })).toBeDisabled();
    reading.resolve(preset);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect((await open(user, "Preset: Kênh A")).getByRole("button", { name: "Apply another preset…" })).toBeEnabled();
  });

  it("says when the presets cannot be read", async () => {
    const a = studioApi({ detail: { source: { preset_id: "pr1", preset_revision: 2 } } }).fail("GET", "/presets", { status: 500, code: "INTERNAL_ERROR", message: "presets are down" });
    const { user } = renderStudio({ api: a });
    const popover = await open(user, /^Preset/);
    expect(await popover.findByRole("alert")).toHaveTextContent("presets are down");
  });

  it("Save as preset takes the capture settings as edited, not as last saved", async () => {
    const preset = matching({ extraction_defaults: { mode: "ocr", region: null, sample_fps: 4, ocr_merge_gap_ms: 750, ocr_model_id: null, asr_model_id: null } });
    const a = api(preset).on("GET", "/presets/pr1", preset)
      .on("POST", "/presets/from-source", (b) => ({ preset: { ...(b as { preset: PresetValue }).preset, id: "pr2", revision: 1, created_at: "", updated_at: "" }, created_library_items: [] }));
    const { user } = renderStudio({ api: a });
    await user.click((await open(user, /^Preset: Kênh A · 1 item differs/)).getByRole("button", { name: "Re-apply preset" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await user.click((await open(user, "Preset: Kênh A")).getByRole("button", { name: "Save as preset…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Save this setup as a preset" }));
    await user.type(dialog.getByRole("textbox", { name: "Preset name" }), "Mới");
    await user.click(dialog.getByRole("button", { name: "Save as preset" }));
    await waitFor(() => expect(a.calls.some((c) => c.method === "POST" && c.path === "/presets/from-source")).toBe(true));
    expect((a.calls.find((c) => c.method === "POST" && c.path === "/presets/from-source")!.body as { preset: PresetValue }).preset.extraction_defaults?.sample_fps).toBe(4);
  });

  describe("Save as preset and the voice library", () => {
    const video = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, reference_artifact_id: "art-1", reference_sha256: "sha-1", reference_text: "xin chào" } };
    const libraryVoice = { id: "lib-1", name: "Giọng A", transcript: "xin chào", sha256: "sha-1", duration_ms: 5000, needs_replacement: false, used_by: [], created_at: "", updated_at: "" };
    const saveApi = (voices: unknown[]) => studioApi({ editor: { localization_settings: video } }).on("GET", "/voices", voices)
      .on("POST", "/presets/from-source", (b) => ({ preset: { ...(b as { preset: PresetValue }).preset, id: "pr2", revision: 1, created_at: "", updated_at: "" }, created_library_items: [] }));
    async function saveAs(user: UserEvent) {
      await user.click((await open(user, "No preset")).getByRole("button", { name: "Save as preset…" }));
      const dialog = within(await screen.findByRole("dialog", { name: "Save this setup as a preset" }));
      await user.type(dialog.getByRole("textbox", { name: "Preset name" }), "Mới");
      return dialog;
    }

    it("points the preset at the library voice whose content is the video's", async () => {
      const a = saveApi([libraryVoice]);
      const { user } = renderStudio({ api: a });
      const dialog = await saveAs(user);
      expect(dialog.queryByText(/not in the library/)).toBeNull();
      await waitFor(() => expect(dialog.getByRole("button", { name: "Save as preset" })).toBeEnabled());
      await user.click(dialog.getByRole("button", { name: "Save as preset" }));
      await waitFor(() => expect(a.calls.some((c) => c.method === "POST" && c.path === "/presets/from-source")).toBe(true));
      const body = (a.calls.find((c) => c.method === "POST" && c.path === "/presets/from-source")!.body as { preset: PresetValue }).preset;
      expect(body.voice?.reference_asset_id).toBe("lib-1");
    });

    const edited = { ...libraryVoice, id: "lib-0", transcript: "lời đã sửa trong kho" };
    it.each([
      ["matches the voice by its content alone", [edited], "lib-0"],
      ["prefers, among voices with the same content, the one that also says the same", [edited, libraryVoice], "lib-1"],
    ])("%s", async (_name, voices, expected) => {
      const a = saveApi(voices);
      const { user } = renderStudio({ api: a });
      const dialog = await saveAs(user);
      await waitFor(() => expect(dialog.getByRole("button", { name: "Save as preset" })).toBeEnabled());
      expect(dialog.queryByText(/not in the library/)).toBeNull();
      await user.click(dialog.getByRole("button", { name: "Save as preset" }));
      await waitFor(() => expect(a.calls.some((c) => c.method === "POST" && c.path === "/presets/from-source")).toBe(true));
      expect((a.calls.find((c) => c.method === "POST" && c.path === "/presets/from-source")!.body as { preset: PresetValue }).preset.voice?.reference_asset_id).toBe(expected);
    });

    it("says the video's voice is not in the library, and saves the preset without a voice", async () => {
      const a = saveApi([{ ...libraryVoice, sha256: "other" }]);
      const { user } = renderStudio({ api: a });
      const dialog = await saveAs(user);
      expect(await dialog.findByText("This video's voice is not in the library, so the preset will have no voice.")).toBeInTheDocument();
      await user.click(dialog.getByRole("button", { name: "Save as preset" }));
      await waitFor(() => expect(a.calls.some((c) => c.method === "POST" && c.path === "/presets/from-source")).toBe(true));
      expect((a.calls.find((c) => c.path === "/presets/from-source" && c.method === "POST")!.body as { preset: PresetValue }).preset.voice?.reference_asset_id).toBeNull();
    });
  });

  describe("with a library subtitle style", () => {
    /** The library style sets presentation fields the preset's own style does not have, as a video made from this preset holds them. */
    function styled(): { preset: Preset; item: SubtitleStyleLibraryItem } {
      const own = editor.render_spec.subtitle_style!;
      const preset = matching({ subtitle_style_id: "st1" });
      preset.render_spec_defaults = { ...editor.render_spec, subtitle_style: { ...own, font_family: "Preset Own Font", primary_color: "#123456FF" } as typeof own };
      const { font_artifact_id: _font, alignment: _a, margin_left_px: _l, margin_right_px: _r, margin_vertical_px: _v, ...presentation } = own;
      return { preset, item: { id: "st1", name: "Vàng", font_sha256: null, revision: 1, created_at: "", updated_at: "", created_by_preset_id: null, used_by: [], style: presentation as SubtitleStyleLibraryItem["style"] } };
    }

    it("compares the video with the resolved style: the library style wins over the one stored in the preset", async () => {
      const { preset, item } = styled();
      renderStudio({ api: api(preset).on("GET", "/subtitle-style-library/st1", item) });
      await chip("Preset: Kênh A");
      await waitFor(() => expect(screen.queryByText(/differ/)).toBeNull());
      expect(screen.getByRole("button", { name: /^Preset: Kênh A$/ })).toBeInTheDocument();
    });

    it("leaves the style row open when the library style cannot be read, and counts nothing for it", async () => {
      const { preset } = styled();
      const { user } = renderStudio({ api: api(preset).fail("GET", "/subtitle-style-library/st1", { status: 404, code: "NOT_FOUND" }) });
      const popover = await open(user, /^Preset: Kênh A/);
      expect(popover.queryByText("Differs from preset")).toBeNull();
    });
  });
});
