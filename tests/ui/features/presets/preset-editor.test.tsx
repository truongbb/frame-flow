import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import type { PresetUpdate, PresetValue, SubtitleStyleLibraryItem, WatermarkLibraryItem, WatermarkSlot } from "@/lib/api/types";
import type { Voice } from "@/features/voices/api";
import { translateIn } from "@/i18n";

beforeEach(() => {
  useConnectionStore.getState().reset(); useProjectStore.getState().clear();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:preview-1"), revokeObjectURL: vi.fn() }));
});
afterEach(() => vi.unstubAllGlobals());

function presetApi(preset = fx.preset({ revision: 3 })): MockApi {
  return createMockApi().on("GET", `/presets/${preset.id}`, preset).on("GET", "/settings/providers", fx.providers())
    .on("GET", "/models", { models: [fx.model()] }).on("GET", "/watermark-library", []).on("GET", "/subtitle-style-library", []);
}

const voice = (o: Partial<Voice> = {}): Voice => ({ id: "v1", name: "Giọng nữ", transcript: "xin chào", sha256: "a".repeat(64), duration_ms: 5000, needs_replacement: false, used_by: [], created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", ...o });
const lastPut = (api: MockApi) => api.calls.filter((c) => c.method === "PUT").at(-1)?.body as PresetUpdate;
function drag(el: Element, from: [number, number], to: [number, number]) {
  stubRect(el, { left: 0, top: 0, width: 1000, height: 500 });
  fireEvent.pointerDown(el, { clientX: from[0], clientY: from[1], pointerId: 1, button: 0 });
  fireEvent.pointerMove(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
  fireEvent.pointerUp(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
}

describe("preset editor", () => {
  it("creates a preset and enables asset upload after the first save", async () => {
    const api = createMockApi().on("GET", "/settings/providers", fx.providers()).on("GET", "/models", { models: [] }).on("GET", "/watermark-library", []).on("GET", "/subtitle-style-library", [])
      .on("POST", "/presets", (body: unknown) => ({ ...(body as PresetValue), id: "pr1", revision: 1, created_at: "", updated_at: "" }))
      .on("GET", "/presets/pr1", (_b: unknown) => ({ ...fx.preset(), name: "Douyin 9:16" }));
    const { user, location } = renderApp({ route: "/presets/new", api });
    expect(await screen.findByText("Save the preset first to upload files")).toBeVisible();
    await user.type(screen.getByLabelText("Name", { selector: "input" }), "Douyin 9:16");
    await user.selectOptions(screen.getByLabelText("Mode"), "asr");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(location()).toBe("/presets/pr1"));
    expect((api.calls.find((c) => c.method === "POST")!.body as PresetValue).name).toBe("Douyin 9:16");
    await waitFor(() => expect(screen.queryByText("Save the preset first to upload files")).toBeNull());
    expect(screen.getByLabelText("Font file")).toBeEnabled();
    expect(screen.getByLabelText("Name", { selector: "input" })).toHaveValue("Douyin 9:16");
  });
  it("saves with the loaded revision and keeps the draft on REVISION_CONFLICT", async () => {
    const api = presetApi().fail("PUT", "/presets/pr1", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 4 } });
    const { user } = renderApp({ route: "/presets/pr1", api });
    const speed = await screen.findByLabelText("Max speed");
    await user.clear(speed); await user.type(speed, "1.3");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/now revision 4/)).toBeVisible();
    expect(lastPut(api).expected_revision).toBe(3);
    expect(screen.getByLabelText("Max speed")).toHaveValue(1.3);
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.calls.filter((c) => c.method === "PUT")).toHaveLength(2));
    expect(lastPut(api).expected_revision).toBe(3);
    expect(lastPut(api).value.fitting!.max_speed).toBe(1.3);
  });
  it("offers Save only while something is unsaved, and says when it is saved", async () => {
    const api = presetApi(fx.preset({ revision: 3 }));
    const save = api.defer("PUT", "/presets/pr1");
    const { user } = renderApp({ route: "/presets/pr1", api });
    const speed = await screen.findByLabelText("Max speed");
    const original = (speed as HTMLInputElement).value;
    const button = () => screen.getByRole("button", { name: "Save" });
    const bar = within(screen.getByTestId("preset-editor-bar"));
    expect(button()).toBeDisabled();
    expect(bar.getByText("Saved")).toBeVisible();
    await user.clear(speed); await user.type(speed, "1.3");
    expect(button()).toBeEnabled();
    expect(bar.getByText("Unsaved changes")).toBeVisible();
    await user.clear(speed); await user.type(speed, original);
    expect(button()).toBeDisabled();                                                          // back to what is saved
    await user.clear(speed); await user.type(speed, "1.3");
    await user.click(button());
    await user.clear(speed); await user.type(speed, "1.4");                                   // edited while the save is on its way
    save.resolve(fx.preset({ revision: 4 }));
    expect(await screen.findByText(`Preset "${fx.preset().name}" saved.`)).toBeInTheDocument();
    expect(lastPut(api).value.fitting!.max_speed).toBe(1.3);
    expect(button()).toBeEnabled();
    api.on("PUT", "/presets/pr1", fx.preset({ revision: 5 }));
    await user.click(button());
    await waitFor(() => expect(lastPut(api).value.fitting!.max_speed).toBe(1.4));
    await waitFor(() => expect(bar.getByText("Saved")).toBeVisible());
    expect(button()).toBeDisabled();
  });
  it("saves which original captions videos with this preset hide", async () => {
    const api = presetApi(fx.preset({ revision: 3 })).on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    const select = await screen.findByLabelText("Cover and subtitle position");
    expect(select).toHaveValue("main");
    await user.selectOptions(select, "Follow each caption");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.render_spec_defaults!.subtitle_cover).toBe("follow");
  });

  it("draws the subtitle region on the sample frame and sends it normalized", async () => {
    const api = presetApi(fx.preset({ revision: 3, extraction_defaults: { region: null, mode: "ocr" } })).on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    const surface = await screen.findByRole("application", { name: "OCR search area" });
    drag(surface, [100, 400], [900, 480]);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.extraction_defaults!.region).toEqual({ x: 0.1, y: 0.8, width: 0.8, height: 0.16 });
  });
  it("uploads a watermark image and references the returned preset asset id", async () => {
    const api = presetApi(fx.preset({ revision: 3, render_spec_defaults: { watermarks: [] } }))
      .on("POST", "/presets/pr1/assets", { id: "pa1", owner_preset_id: "pr1", kind: "watermark", rel_path: "x.png", sha256: "s", size_bytes: 4, created_at: "" })
      .on("GET", "/presets/pr1/assets/pa1/content", new Blob(["png"], { type: "image/png" }))
      .on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    drag(await screen.findByRole("application", { name: "Watermark" }), [10, 10], [200, 100]);
    await user.selectOptions(await screen.findByLabelText("Watermark type"), "image");
    await user.upload(screen.getByLabelText("Image"), new File([new Uint8Array([137, 80, 78, 71])], "logo.png", { type: "image/png" }));
    const upload = await waitFor(() => { const c = api.calls.find((x) => x.path === "/presets/pr1/assets"); expect(c).toBeDefined(); return c!; });
    expect((upload.body as FormData).get("kind")).toBe("watermark");
    expect(upload.projectId).toBeUndefined();
    await waitFor(() => expect(screen.getByText("Uploaded file in use")).toBeVisible());
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    // The preset saves its watermarks as slots and no longer in the inline list.
    expect(lastPut(api).value.render_spec_defaults!.watermarks).toEqual([]);
    expect(lastPut(api).value.watermark_slots![0]).toMatchObject({ source: "inline", inline: { kind: "image", image_artifact_id: "pa1", text: null } });
  });
  it("edits glossary terms and sends them as a mapping", async () => {
    const preset = fx.preset({ revision: 3 });
    preset.translation_profile!.glossary = {};
    const api = presetApi(preset).on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    await user.click(await screen.findByRole("button", { name: "Add term" }));
    await user.type(screen.getByLabelText("Chinese term 1"), "抖音");
    await user.type(screen.getByLabelText("Vietnamese term 1"), "Douyin");
    await user.click(screen.getByRole("button", { name: "Add term" }));
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.click(screen.getAllByRole("button", { name: /Remove term/ })[1]);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.translation_profile!.glossary).toEqual({ "抖音": "Douyin" });
  });
  it("lists only TTS-role providers and the selected provider's capability voices", async () => {
    renderApp({ route: "/presets/pr1", api: presetApi() });
    const tts = await screen.findByLabelText("TTS provider");
    await waitFor(() => expect(within(tts).getAllByRole("option").map((o) => o.textContent)).toEqual(["tts-test"]));
    expect(within(screen.getByLabelText("Voice", { selector: "select" })).getAllByRole("option").map((o) => o.textContent)).toEqual(["Vietnamese 1", "Vietnamese 2"]);
    expect(within(screen.getByLabelText("Translation provider")).getAllByRole("option").map((o) => o.textContent)).toEqual(["llm-test"]);
    expect(screen.getByLabelText("TTS model")).toHaveAttribute("placeholder", "tts-default");
  });
  it("previews an uploaded watermark image from the preset asset content route", async () => {
    const api = presetApi().on("GET", "/presets/pr1/assets/pa1/content", new Blob(["png"], { type: "image/png" }));
    const view = renderApp({ route: "/presets/pr1", api });
    const group = await screen.findByRole("group", { name: "Watermark 1" });
    await waitFor(() => expect(group.querySelector("img")).toHaveAttribute("src", "blob:preview-1"));
    expect(group.querySelector("img")).toHaveStyle({ opacity: "0.8" });
    expect(api.calls.find((c) => c.path === "/presets/pr1/assets/pa1/content")?.projectId).toBeUndefined();
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:preview-1");
  });
  it("asks for confirmation before deleting and then calls DELETE", async () => {
    const api = presetApi().on("DELETE", "/presets/pr1", undefined).on("GET", "/presets", []);
    const { user, location } = renderApp({ route: "/presets/pr1", api });
    await user.click(await screen.findByRole("button", { name: "Delete preset" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("Delete this preset? Batches that already used it keep their own copy.");
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Delete preset" }));
    await waitFor(() => expect(location()).toBe("/presets"));
    expect(api.calls.some((c) => c.method === "DELETE" && c.path === "/presets/pr1")).toBe(true);
  });
  it("shows server field errors next to the fitting section", async () => {
    const api = presetApi().fail("PUT", "/presets/pr1", { status: 422, code: "VALIDATION_FAILED", message: "Invalid preset", field_errors: { "body.value.fitting.max_speed": ["too high for this voice"] } });
    const { user } = renderApp({ route: "/presets/pr1", api });
    const speed = await screen.findByLabelText("Max speed");
    await user.clear(speed); await user.type(speed, "1.4");
    await user.click(screen.getByRole("button", { name: "Save" }));
    const fitting = screen.getByRole("region", { name: "Fitting" });
    expect(await within(fitting).findByText("too high for this voice")).toBeVisible();
    expect(await screen.findByText(/^Preset not saved: Some values are not valid/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();                       // still unsaved, so it can be tried again
  });
  it("adjusts the original audio and Vietnamese voice volumes independently", async () => {
    const api = presetApi().on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    const original = await screen.findByRole("slider", { name: "Original audio volume" });
    original.focus(); await user.keyboard("{Home}" + "{ArrowRight}".repeat(6));
    const voice = screen.getByRole("slider", { name: "Vietnamese voice volume" });
    voice.focus(); await user.keyboard("{End}" + "{ArrowLeft}".repeat(10));
    expect(original).toHaveAttribute("aria-valuenow", "0.3");
    expect(voice).toHaveAttribute("aria-valuenow", "1.5");
    expect(screen.getByText("30%")).toBeVisible();
    expect(screen.getByText("150%")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.render_spec_defaults!.audio).toMatchObject({ original_volume: 0.3, voice_volume: 1.5 });
  });
  it("names separated background and original vocals separately in an imported preset", async () => {
    const preset = fx.preset({ revision: 3 });
    const spec = preset.render_spec_defaults!;
    preset.render_spec_defaults = { ...spec, audio: { ...spec.audio!, music_mode: "background_plus_vocals", vocals_volume: 0.15 } };
    const api = presetApi(preset).on("PUT", "/presets/pr1", { ...preset, revision: 4 });
    const { user } = renderApp({ route: "/presets/pr1", api });
    const background = await screen.findByRole("slider", { name: "Background volume" });
    const originalVocals = screen.getByRole("slider", { name: "Original vocals volume" });
    fireEvent.keyDown(background, { key: "Home" });
    fireEvent.keyDown(originalVocals, { key: "End" });
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.render_spec_defaults!.audio).toMatchObject({ original_volume: 0, vocals_volume: 1 });
  });
  it("lists presets with revision and auto-run", async () => {
    renderApp({ route: "/presets", api: createMockApi().on("GET", "/presets", [fx.preset({ revision: 5, auto_run_until: "voiced" })]) });
    expect(await screen.findByText("Revision 5")).toBeVisible();
    expect(screen.getByText("Runs until: Voice")).toBeVisible();
    expect(screen.getByRole("link", { name: /Open preset/ })).toHaveAttribute("href", "/presets/pr1");
    expect(screen.getByRole("link", { name: "New preset" })).toHaveAttribute("href", "/presets/new");
  });
});

const f5Providers = { providers: [fx.providerView({ provider_id: "f5", role: "tts", adapter: "f5_local", capabilities: { local: true, requires_key: false, requires_reference: true } })] };
function newPresetApi(): MockApi {
  return createMockApi().on("GET", "/settings/providers", f5Providers).on("GET", "/models", { models: [] }).on("GET", "/watermark-library", []).on("GET", "/subtitle-style-library", [])
    .on("POST", "/presets", (body: unknown) => ({ ...(body as PresetValue), id: "pr1", revision: 1, created_at: "", updated_at: "" }))
    .on("GET", "/presets/pr1", fx.preset({ revision: 1, voice: { provider: "f5" } })).on("GET", "/voices", [])
    .on("PUT", "/presets/pr1", (body: unknown) => ({ ...fx.preset(), ...(body as PresetUpdate).value, id: "pr1", revision: (body as PresetUpdate).expected_revision + 1 }));
}
async function pickF5(user: ReturnType<typeof renderApp>["user"]) {
  await user.type(await screen.findByLabelText("Name", { selector: "input" }), "Giọng F5");
  await user.selectOptions(screen.getByLabelText("TTS provider"), "f5");
}

describe("preset voice from the library", () => {
  const f5Api = (preset = fx.preset({ voice: { provider: "f5" } }), voices: Voice[] = [voice(), voice({ id: "v2", name: "Giọng nam" })]) =>
    presetApi(preset).on("GET", "/settings/providers", f5Providers).on("GET", "/voices", voices)
      .on("GET", "/voices/v1/content", new Blob(["wav"], { type: "audio/wav" })).on("GET", "/voices/v2/content", new Blob(["wav"], { type: "audio/wav" }))
      .on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));

  it("preset voice is chosen from the library, with \"Không chọn giọng\"", async () => {
    const api = f5Api();
    const { user } = renderApp({ route: "/presets/pr1", api });
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["No voice", "Giọng nữ", "Giọng nam"]));
    expect(select).toHaveValue("");
    await user.selectOptions(select, "v2");
    expect(await screen.findByLabelText("Voice sample playback")).toHaveAttribute("src", "blob:preview-1");
    expect(api.calls.some((c) => c.path === "/voices/v2/content")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.voice?.reference_asset_id).toBe("v2");
    await user.selectOptions(select, "");
    expect(screen.queryByLabelText("Voice sample playback")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api).value.voice?.reference_asset_id).toBeNull());
  });
  it("names the empty choice \"Không chọn giọng\" in Vietnamese", async () => {
    renderApp({ route: "/presets/pr1", api: f5Api(), locale: "vi" });
    const select = await screen.findByLabelText(translateIn("vi", "presets.editor.voiceSample"));
    expect(within(select).getAllByRole("option")[0]).toHaveTextContent("Không chọn giọng");
  });
  it("shows the saved voice selected and marks one that needs replacement", async () => {
    const api = f5Api(fx.preset({ voice: { provider: "f5", reference_asset_id: "v2" } }), [voice(), voice({ id: "v2", name: "Giọng nam", needs_replacement: true })]);
    renderApp({ route: "/presets/pr1", api });
    expect(await screen.findByRole("option", { name: "Giọng nam — needs replacement" })).toHaveValue("v2");
    await waitFor(() => expect(screen.getByLabelText("Voice sample")).toHaveValue("v2"));
    expect(screen.getByRole("alert")).toHaveTextContent("Needs replacement: this voice is outside the 3–15 second limit");
  });
  it("keeps a voice the library no longer holds visible instead of showing another one", async () => {
    const api = f5Api(fx.preset({ voice: { provider: "f5", reference_asset_id: "gone" } }));
    renderApp({ route: "/presets/pr1", api });
    expect(await screen.findByRole("option", { name: "Voice removed from the library" })).toHaveValue("gone");
    expect(screen.getByLabelText("Voice sample")).toHaveValue("gone");
    expect(screen.getByRole("alert")).toHaveTextContent("no longer in the library");
  });
  it("explains a voice that the player cannot play", async () => {
    renderApp({ route: "/presets/pr1", api: f5Api(fx.preset({ voice: { provider: "f5", reference_asset_id: "v1" } })) });
    const player = await screen.findByLabelText("Voice sample playback");
    fireEvent.error(player);
    expect(await screen.findByText(/could not be played/)).toBeVisible();
  });
  it("explains a voice whose clip cannot be fetched with the same playback error", async () => {
    const api = f5Api(fx.preset({ voice: { provider: "f5", reference_asset_id: "v1" } }))
      .fail("GET", "/voices/v1/content", { status: 404, code: "NOT_FOUND", message: "missing file" });
    renderApp({ route: "/presets/pr1", api });
    expect(await screen.findByText(/could not be played/)).toBeVisible();
    expect(screen.queryByLabelText("Voice sample playback")).toBeNull();
  });
  it("preset editor links to /voices and has no voice upload", async () => {
    renderApp({ route: "/presets/pr1", api: f5Api() });
    expect(await screen.findByRole("link", { name: "Manage voice samples" })).toHaveAttribute("href", "/voices");
    expect(screen.queryByLabelText(/Reference audio/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Upload reference voice/ })).toBeNull();
    expect(document.querySelector('input[type="file"][accept*="audio"]')).toBeNull();
  });
  it("has no voice field when the engine does not clone a voice", async () => {
    renderApp({ route: "/presets/pr1", api: presetApi().on("GET", "/voices", [voice()]) });
    await screen.findByLabelText("TTS provider");
    expect(screen.queryByLabelText("Voice sample")).toBeNull();
  });
  it("saves a new preset with the voice picked from the library", async () => {
    const api = newPresetApi().on("GET", "/voices", [voice()]).on("GET", "/voices/v1/content", new Blob(["wav"], { type: "audio/wav" }));
    const { user, location } = renderApp({ route: "/presets/new", api });
    await pickF5(user);
    await user.selectOptions(await screen.findByRole("combobox", { name: "Voice sample" }), "v1");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(location()).toBe("/presets/pr1"));
    expect((api.calls.find((c) => c.method === "POST" && c.path === "/presets")!.body as PresetValue).voice?.reference_asset_id).toBe("v1");
  });
});
describe("preset editor layout", () => {
  it("keeps Save and Delete in the sticky action bar and lays the sections out in the responsive grid", async () => {
    renderApp({ route: "/presets/pr1", api: presetApi() });
    const bar = await screen.findByTestId("preset-editor-bar");
    expect(within(bar).getByRole("button", { name: "Save" })).toBeVisible();
    expect(within(bar).getByRole("button", { name: "Delete preset" })).toBeVisible();
    const grid = screen.getByTestId("preset-editor-grid");
    expect(within(grid).getByRole("heading", { name: "Voice" })).toBeVisible();
    // Auto-run is short, so it sits right under the name instead of at the far end of the form.
    expect(within(grid).getAllByRole("heading").slice(0, 2).map((h) => h.textContent)).toEqual(["Name", translateIn("en", "presets.sections.autoRun")]);
    expect(screen.getByTestId("preset-editor-bar")).toHaveClass("sticky");
  });
  it("uses the same sticky bar on the new-preset screen", async () => {
    renderApp({ route: "/presets/new", api: newPresetApi() });
    const bar = await screen.findByTestId("preset-editor-bar");
    expect(within(bar).getByRole("button", { name: "Save" })).toBeVisible();
    expect(screen.getByTestId("preset-editor-grid")).toBeInTheDocument();
  });
});

const libItem = (over: Partial<WatermarkLibraryItem> = {}): WatermarkLibraryItem => ({
  id: "lib1", name: "Logo kênh", kind: "image", text: null, font_size_px: null, font_color: null, outline_color: null, outline_px: null, opacity: 0.9,
  placement: { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 },
  image_sha256: "a".repeat(64), font_sha256: null, revision: 1, created_at: "", updated_at: "", created_by_preset_id: null, used_by: [], ...over,
});
const styleItem = (over: Partial<SubtitleStyleLibraryItem> = {}): SubtitleStyleLibraryItem => ({
  id: "st1", name: "Vàng đậm", font_sha256: null, revision: 1, created_at: "", updated_at: "", created_by_preset_id: null, used_by: [],
  style: { font_family: "Noto Sans", font_size_px: 52, font_weight: 700, primary_color: "#FFD400FF", outline_color: "#000000FF", outline_px: 3, background_direction: "horizontal",
    background_shape: "square", background_radius_px: 12, shadow_px: 0, background_rgba: null, background_end_rgba: null }, ...over,
});
const slotsOf = (api: MockApi) => lastPut(api).value.watermark_slots as WatermarkSlot[];

describe("preset editor: watermark slots and library style", () => {
  it("saves a legacy preset's watermarks as inline slots, in order, with the inline list cleared", async () => {
    const legacy = fx.preset({ revision: 3, render_spec_defaults: { watermarks: [
      { id: "wa", kind: "text", text: "A", image_artifact_id: null, opacity: 1, enabled: true, rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.1 } },
      { id: "wb", kind: "text", text: "B", image_artifact_id: null, opacity: 1, enabled: true, rect: { x: 0.5, y: 0.5, width: 0.2, height: 0.1 } },
    ] } });
    const api = presetApi(legacy).on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    const list = await screen.findByRole("list", { name: "Preset watermarks" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(within(list).getAllByText("preset's own")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();               // the conversion alone is not a change
    await user.click(screen.getByRole("checkbox", { name: "Enable Watermark 2" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.render_spec_defaults!.watermarks).toEqual([]);
    expect(slotsOf(api).map((s) => [s.slot_id, s.source, s.enabled, s.inline?.text, s.inline?.enabled])).toEqual([["wa", "inline", true, "A", true], ["wb", "inline", false, "B", false]]);
  });
  it("adds library items (one twice), reorders and switches slots, and saves them as library slots", async () => {
    const api = presetApi(fx.preset({ revision: 3, render_spec_defaults: { watermarks: [] } }))
      .on("GET", "/watermark-library", [libItem(), libItem({ id: "lib2", name: "Tên kênh", kind: "text", text: "@kenh", font_size_px: 40, image_sha256: null })])
      .on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    expect(await screen.findByText("This preset has no watermarks.")).toBeVisible();
    for (const names of [["Logo kênh", "Tên kênh"], ["Logo kênh"]]) {
      await user.click(screen.getByRole("button", { name: "Add from library" }));
      for (const n of names) await user.click(await screen.findByRole("checkbox", { name: `Pick ${n}` }));
      await user.click(screen.getByRole("button", { name: "Add selected" }));
    }
    const list = screen.getByRole("list", { name: "Preset watermarks" });
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([expect.stringContaining("Logo kênh"), expect.stringContaining("Tên kênh"), expect.stringContaining("Logo kênh")]);
    await user.click(screen.getAllByRole("button", { name: "Move Logo kênh up" })[1]);       // the second Logo moves above Tên kênh
    await user.click(screen.getByRole("checkbox", { name: "Enable Tên kênh" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    const saved = slotsOf(api);
    expect(saved.map((s) => [s.source, s.library_id, s.enabled])).toEqual([["library", "lib1", true], ["library", "lib1", true], ["library", "lib2", false]]);
    expect(new Set(saved.map((s) => s.slot_id)).size).toBe(3);
    expect(saved.every((s) => s.inline == null)).toBe(true);
  });
  it("draws a library slot on the sample frames at the rect the placement formula gives, from the library content", async () => {
    const slots: WatermarkSlot[] = [{ slot_id: "s1", source: "library", library_id: "lib1", enabled: true }];
    const api = presetApi(fx.preset({ revision: 3, watermark_slots: slots, render_spec_defaults: { watermarks: [] } }))
      .on("GET", "/watermark-library", [libItem()])
      .on("GET", "/watermark-library/lib1/content?part=image", new Blob(["png"], { type: "image/png" }));
    renderApp({ route: "/presets/pr1", api });
    const portrait = await screen.findByTestId("preview-s1-1080");
    const landscape = await screen.findByTestId("preview-s1-1920");
    await waitFor(() => expect(portrait.querySelector("img")).toHaveAttribute("src", "blob:preview-1"));
    expect(api.calls.some((c) => c.path === "/watermark-library/lib1/content?part=image" && c.projectId === undefined)).toBe(true);
    // The image is 200×100: it has no rect until its size is known.
    expect(portrait).toHaveStyle({ visibility: "hidden" });
    for (const box of [portrait, landscape]) {
      const img = box.querySelector("img")!;
      Object.defineProperty(img, "naturalWidth", { value: 200 });
      Object.defineProperty(img, "naturalHeight", { value: 100 });
      fireEvent.load(img);
    }
    // 1080×1920: width 15% = 162, height 81, margins 3% = 32.4 and 57.6, anchored bottom right.
    await waitFor(() => expect(portrait).toHaveStyle({ visibility: "visible" }));
    const pct = (el: HTMLElement, k: "left" | "top" | "width" | "height") => parseFloat(el.style[k]);
    expect(pct(portrait, "left")).toBeCloseTo(((1080 - 32.4 - 162) / 1080) * 100, 3);
    expect(pct(portrait, "top")).toBeCloseTo(((1920 - 57.6 - 81) / 1920) * 100, 3);
    expect(pct(portrait, "width")).toBeCloseTo(15, 3);
    expect(pct(portrait, "height")).toBeCloseTo((81 / 1920) * 100, 3);
    // 1920×1080: width 288, height 144, margins 57.6 and 32.4.
    await waitFor(() => expect(landscape).toHaveStyle({ visibility: "visible" }));
    expect(pct(landscape, "left")).toBeCloseTo(((1920 - 57.6 - 288) / 1920) * 100, 3);
    expect(pct(landscape, "top")).toBeCloseTo(((1080 - 32.4 - 144) / 1080) * 100, 3);
  });
  it("draws neither a disabled slot nor a library item that is gone, and says so", async () => {
    const slots: WatermarkSlot[] = [
      { slot_id: "off", source: "library", library_id: "lib1", enabled: false },
      { slot_id: "gone", source: "library", library_id: "nope", enabled: true },
    ];
    const api = presetApi(fx.preset({ revision: 3, watermark_slots: slots, render_spec_defaults: { watermarks: [] } })).on("GET", "/watermark-library", [libItem()]);
    renderApp({ route: "/presets/pr1", api });
    expect(await screen.findByText("This library item was deleted. Remove it from the preset or add another one.")).toBeVisible();
    expect(screen.queryByTestId("preview-off-1080")).toBeNull();
    expect(screen.queryByTestId("preview-gone-1080")).toBeNull();
  });
  it("picks one library subtitle style or none; a chosen one hides the font file and leaves only the position fields", async () => {
    const api = presetApi(fx.preset({ revision: 3 })).on("GET", "/subtitle-style-library", [styleItem()]).on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    const pick = await screen.findByLabelText("Subtitle style from the library");
    expect(screen.getByLabelText("Font file")).toBeVisible();
    expect(screen.queryByLabelText("Left margin (px)")).toBeNull();
    await user.selectOptions(pick, "st1");
    expect(screen.queryByLabelText("Font file")).toBeNull();
    expect(screen.getByText("Noto Sans, 52px")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Subtitle alignment"), "8");
    await user.clear(screen.getByLabelText("Vertical margin (px)")); await user.type(screen.getByLabelText("Vertical margin (px)"), "90");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.subtitle_style_id).toBe("st1");
    expect(lastPut(api).value.render_spec_defaults!.subtitle_style).toMatchObject({ alignment: 8, margin_vertical_px: 90 });
    await user.selectOptions(pick, "");
    expect(screen.getByLabelText("Font file")).toBeVisible();
  });
  it("keeps a subtitle style the library no longer holds visible, with a warning", async () => {
    const api = presetApi(fx.preset({ revision: 3, subtitle_style_id: "gone" }));
    renderApp({ route: "/presets/pr1", api });
    expect(await screen.findByText("This subtitle style is no longer in the library. Pick another one or “None”.")).toBeVisible();
  });
  it("shows the engine's field errors of an inline slot in the watermark section", async () => {
    const api = presetApi().fail("PUT", "/presets/pr1", { status: 422, code: "VALIDATION_FAILED", message: "Invalid preset", field_errors: { "body.value.watermark_slots.0.inline.image_artifact_id": ["image is not in this preset"] } });
    const { user } = renderApp({ route: "/presets/pr1", api });
    const speed = await screen.findByLabelText("Max speed");
    await user.clear(speed); await user.type(speed, "1.3");
    await user.click(screen.getByRole("button", { name: "Save" }));
    const section = screen.getByRole("region", { name: "Watermarks" });
    expect(await within(section).findByText("image is not in this preset")).toBeVisible();
  });
});
