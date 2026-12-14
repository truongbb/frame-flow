import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { stubRect } from "../../setup";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import type { PresetUpdate, PresetValue } from "@/lib/api/types";

beforeEach(() => {
  useConnectionStore.getState().reset(); useProjectStore.getState().clear();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:preview-1"), revokeObjectURL: vi.fn() }));
});
afterEach(() => vi.unstubAllGlobals());

function presetApi(preset = fx.preset({ revision: 3 })): MockApi {
  return createMockApi().on("GET", `/presets/${preset.id}`, preset).on("GET", "/settings/providers", fx.providers())
    .on("GET", "/models", { models: [fx.model()] });
}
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
  it("draws the subtitle region on the sample frame and sends it normalized", async () => {
    const api = presetApi(fx.preset({ revision: 3, extraction_defaults: { region: null, mode: "ocr" } })).on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    const surface = await screen.findByRole("application", { name: "Subtitle region" });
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
    await user.click(screen.getAllByRole("button", { name: "Remove" })[1]);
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
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Delete this preset? Batches that already used it keep their own copy.");
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Delete preset" }));
    await waitFor(() => expect(location()).toBe("/presets"));
    expect(api.calls.some((c) => c.method === "DELETE" && c.path === "/presets/pr1")).toBe(true);
  });
  it("shows server field errors next to the fitting section", async () => {
    const api = presetApi().fail("PUT", "/presets/pr1", { status: 422, code: "VALIDATION_FAILED", message: "Invalid preset", field_errors: { "body.value.fitting.max_speed": ["too high for this voice"] } });
    const { user } = renderApp({ route: "/presets/pr1", api });
    await user.click(await screen.findByRole("button", { name: "Save" }));
    const fitting = screen.getByRole("region", { name: "Fitting" });
    expect(await within(fitting).findByText("too high for this voice")).toBeVisible();
  });
  it("adjusts the original audio and Vietnamese voice volumes independently", async () => {
    const api = presetApi().on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
    const { user } = renderApp({ route: "/presets/pr1", api });
    fireEvent.change(await screen.findByLabelText("Original audio volume"), { target: { value: "0.3" } });
    fireEvent.change(screen.getByLabelText("Vietnamese voice volume"), { target: { value: "1.5" } });
    expect(screen.getByText("30%")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(lastPut(api)).toBeDefined());
    expect(lastPut(api).value.render_spec_defaults!.audio).toMatchObject({ original_volume: 0.3, voice_volume: 1.5 });
  });
  it("lists presets with revision and auto-run", async () => {
    renderApp({ route: "/presets", api: createMockApi().on("GET", "/presets", [fx.preset({ revision: 5, auto_run_until: "voiced" })]) });
    expect(await screen.findByText("Revision 5 · Runs until: Voice")).toBeVisible();
    expect(screen.getByRole("link", { name: "New preset" })).toHaveAttribute("href", "/presets/new");
  });
});

it("uploads reference audio with transcript and saves the selected voice", async () => {
  const preset = fx.preset({ voice: { provider: "f5" } });
  const api = presetApi(preset).on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "f5", role: "tts", adapter: "f5_local", capabilities: { local: true, requires_key: false, requires_reference: true } })] })
    .on("POST", "/presets/pr1/assets", { id: "ref1", kind: "voice_reference", transcript: "Xin chào" })
    .on("GET", "/presets/pr1/assets/ref1/content", new Blob(["wav"], { type: "audio/wav" }))
    .on("PUT", "/presets/pr1", fx.preset({ revision: 4 }));
  const { user } = renderApp({ route: "/presets/pr1", api });
  const upload = await screen.findByLabelText("Reference audio");
  await user.upload(upload, new File(["wav"], "voice.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Upload reference voice" }));
  expect(await screen.findByText(/Enter the exact transcript/)).toBeVisible();
  expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  await user.type(screen.getByLabelText("Reference transcript"), "Xin chào");
  await user.click(screen.getByRole("button", { name: "Upload reference voice" }));
  await waitFor(() => expect(screen.getByLabelText("Selected reference voice")).toHaveValue("ref1"));
  expect(await screen.findByLabelText("Reference voice playback")).toBeVisible();
  const call = api.calls.find((c) => c.method === "POST")!;
  expect((call.body as FormData).get("kind")).toBe("voice_reference");
  expect((call.body as FormData).get("transcript")).toBe("Xin chào");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(lastPut(api).value.voice?.reference_asset_id).toBe("ref1"));
  await user.click(screen.getByRole("button", { name: "Remove reference voice" }));
  expect(screen.queryByLabelText("Reference voice playback")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(lastPut(api).value.voice?.reference_asset_id).toBeNull());
});
