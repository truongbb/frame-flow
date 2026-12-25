import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import type { PresetUpdate, PresetValue } from "@/lib/api/types";
import type { Voice } from "@/features/voices/api";
import { translateIn } from "@/i18n";

beforeEach(() => {
  useConnectionStore.getState().reset(); useProjectStore.getState().clear();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:preview-1"), revokeObjectURL: vi.fn() }));
});
afterEach(() => vi.unstubAllGlobals());

function presetApi(preset = fx.preset({ revision: 3 })): MockApi {
  return createMockApi().on("GET", `/presets/${preset.id}`, preset).on("GET", "/settings/providers", fx.providers())
    .on("GET", "/models", { models: [fx.model()] });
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
    const api = createMockApi().on("GET", "/settings/providers", fx.providers()).on("GET", "/models", { models: [] })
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
    expect(lastPut(api).value.render_spec_defaults!.watermarks![0]).toMatchObject({ kind: "image", image_artifact_id: "pa1", text: null });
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
  return createMockApi().on("GET", "/settings/providers", f5Providers).on("GET", "/models", { models: [] })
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
