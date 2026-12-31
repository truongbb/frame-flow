import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { BatchCreate } from "@/lib/api/types";
import type { Voice } from "@/features/voices/api";
import { translateIn } from "@/i18n";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const URL1 = "https://www.bilibili.com/video/BV1x";
function intakeApi(): MockApi {
  return createMockApi().on("GET", "/projects/p1", fx.project()).on("GET", "/presets", [fx.preset({ id: "pr1", name: "Douyin 9:16" })])
    .on("GET", "/batches/b1", fx.batchView());
}
const voice = (o: Partial<Voice> = {}): Voice => ({ id: "v1", name: "Giọng nữ", transcript: "xin chào", sha256: "a".repeat(64), duration_ms: 5000, needs_replacement: false, used_by: [], created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", ...o });
const f5Provider = () => fx.providerView({ provider_id: "f5", role: "tts", adapter: "f5_local", capabilities: { local: true, requires_key: false, requires_reference: true } });
/** Intake with a preset that has voice v1, a library of two voices and the batch create + start routes. */
function voiceApi(presetOver: Parameters<typeof fx.preset>[0] = {}): MockApi {
  return intakeApi().on("GET", "/presets", [fx.preset({ id: "pr1", name: "Douyin 9:16", voice: { provider: "f5", reference_asset_id: "v1" }, ...presetOver })])
    .on("GET", "/voices", [voice(), voice({ id: "v2", name: "Giọng nam" })])
    .on("GET", "/settings/providers", { providers: [f5Provider()] })
    .on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
    .on("POST", "/batches/b1/start", { batch_id: "b1", batch_revision: 2, status: "running", started: [], skipped: [] });
}
async function addLinkAndPickPreset(user: ReturnType<typeof renderApp>["user"]) {
  await user.type(await screen.findByLabelText("Paste links"), URL1);
  await user.click(screen.getByRole("button", { name: "Add links" }));
  await waitFor(() => expect(screen.getByRole("option", { name: "Douyin 9:16" })).toBeInTheDocument());
  await user.selectOptions(screen.getByLabelText(translateIn("en", "batch.intake.preset")), "pr1");
}
const createBody = (api: MockApi) => api.calls.find((c) => c.method === "POST" && c.path === "/projects/p1/batches")!.body as Record<string, unknown>;
const row = (n: number) => screen.getByRole("row", { name: `Row ${n}` });

describe("batch intake", () => {
  it("validates pasted links per row and blocks start until invalid rows are removed", async () => {
    const { user } = renderApp({ route: "/projects/p1/batches/new", api: intakeApi() });
    await user.type(await screen.findByLabelText("Paste links"), `${URL1}\nhttps://example.com/v\n${URL1}`);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    expect(row(2)).toHaveTextContent("Only Bilibili, Douyin, RedNote, TikTok, Facebook or YouTube links are supported");
    expect(row(3)).toHaveTextContent("Duplicate of row 1");
    const start = screen.getByRole("button", { name: "Download all" });
    expect(start).toBeDisabled();
    await user.click(within(row(3)).getByRole("button", { name: "Remove row 3" }));
    await user.click(within(row(2)).getByRole("button", { name: "Remove row 2" }));
    expect(start).toBeEnabled();
  });
  it("adds picked video files as file rows", async () => {
    const native = createFakeNative({ pickVideoFiles: () => Promise.resolve(["/v/a.MP4", "/v/b.txt"]) });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api: intakeApi(), native });
    await user.click(await screen.findByRole("button", { name: "Add video files…" }));
    expect(await screen.findByRole("row", { name: "Row 1" })).toHaveTextContent("Ready");
    expect(row(2)).toHaveTextContent("Unsupported file type");
  });
  it("creates the batch with SourceInput values and the selected preset, then starts it", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem({ index: 0 }), fx.intakeItem({ index: 1, source_id: "s2" })] })
      .on("POST", "/batches/b1/start", { batch_id: "b1", batch_revision: 2, status: "running", started: [], skipped: [] });
    const native = createFakeNative({ pickVideoFiles: () => Promise.resolve(["/v/a.MP4"]) });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api, native });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Add video files…" }));
    await screen.findByRole("row", { name: "Row 2" });
    await waitFor(() => expect(screen.getByRole("option", { name: "Douyin 9:16" })).toBeInTheDocument());
    await user.selectOptions(screen.getByLabelText(translateIn("en", "batch.intake.preset")), "pr1");
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/batches/b1"));
    const create = api.calls.find((c) => c.method === "POST" && c.path === "/projects/p1/batches")!;
    expect(create.body).toEqual({ name: null, inputs: [{ kind: "url", value: URL1 }, { kind: "file", value: "/v/a.MP4" }], preset_id: "pr1", use_default_preset: false });
    expect(create.projectId).toBe("p1");
    expect(api.calls.find((c) => c.path === "/batches/b1/start")).toMatchObject({ method: "POST", projectId: "p1" });
  });
  it("sends preset_id null for no preset", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
      .on("POST", "/batches/b1/start", { batch_id: "b1", batch_revision: 2, status: "running", started: [], skipped: [] });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect((api.calls.find((c) => c.path === "/projects/p1/batches")!.body as BatchCreate).preset_id).toBeNull();
    expect((api.calls.find((c) => c.path === "/projects/p1/batches")!.body as BatchCreate).use_default_preset).toBe(true);
  });
  it("selects the saved default and applies it to both links and files", async () => {
    const api = voiceApi({ is_default: true });
    const native = createFakeNative({ pickVideoFiles: () => Promise.resolve(["/v/a.mp4"]) });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api, native });
    const preset = await screen.findByLabelText(translateIn("en", "batch.intake.preset"));
    await waitFor(() => expect(preset).toHaveValue("pr1"));
    expect(within(preset).getByRole("option", { name: "Douyin 9:16 (default)" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "This preset fills in" })).toBeVisible();
    await user.type(screen.getByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Add video files…" }));
    await screen.findByRole("row", { name: "Row 2" });
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(createBody(api)).toMatchObject({ preset_id: null, use_default_preset: true,
      inputs: [{ kind: "url", value: URL1 }, { kind: "file", value: "/v/a.mp4" }] }));
  });
  it("uses a different explicitly chosen preset instead of the default", async () => {
    const api = voiceApi().on("GET", "/presets", [fx.preset({ id: "pr1", name: "Default setup", is_default: true }), fx.preset({ id: "pr2", name: "Other setup" })]);
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    const preset = await screen.findByLabelText(translateIn("en", "batch.intake.preset"));
    await waitFor(() => expect(preset).toHaveValue("pr1"));
    await user.selectOptions(preset, "pr2");
    const refresh = api.defer("GET", "/presets");
    act(() => useConnectionStore.setState((s) => ({ generation: s.generation + 1 })));
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/presets")).toHaveLength(2));
    await act(async () => refresh.resolve([fx.preset({ id: "pr1", name: "Default setup", is_default: true }), fx.preset({ id: "pr2", name: "Other setup" })]));
    expect(preset).toHaveValue("pr2");
    await user.type(screen.getByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(createBody(api)).toMatchObject({ preset_id: "pr2", use_default_preset: false }));
  });
  it("lets explicit No preset opt out of the saved default", async () => {
    const api = voiceApi({ is_default: true });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    const preset = await screen.findByLabelText(translateIn("en", "batch.intake.preset"));
    await waitFor(() => expect(preset).toHaveValue("pr1"));
    await user.selectOptions(preset, "");
    expect(screen.queryByRole("region", { name: "This preset fills in" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(createBody(api)).toMatchObject({ preset_id: null, use_default_preset: false }));
  });
  it("does not overwrite an explicit No preset choice when the initial presets fetch finishes late", async () => {
    const api = voiceApi();
    const presets = api.defer("GET", "/presets");
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    const preset = await screen.findByLabelText(translateIn("en", "batch.intake.preset"));
    await user.type(screen.getByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    expect(screen.getByRole("button", { name: "Download all" })).toBeDisabled();
    await user.selectOptions(preset, "");
    expect(screen.getByRole("button", { name: "Download all" })).toBeEnabled();
    await act(async () => presets.resolve([fx.preset({ id: "pr1", name: "Late default", is_default: true })]));
    expect(preset).toHaveValue("");
    expect(screen.queryByRole("region", { name: "This preset fills in" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(createBody(api)).toMatchObject({ preset_id: null, use_default_preset: false }));
  });
  it("blocks an unresolved automatic choice after a fetch error but allows explicit No preset", async () => {
    const api = voiceApi().fail("GET", "/presets", { status: 500, code: "INTERNAL_ERROR", message: "Preset library unavailable" });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await waitFor(() => expect(screen.getAllByRole("alert").some((a) => a.textContent?.includes("Preset library unavailable"))).toBe(true));
    expect(screen.getByRole("button", { name: "Download all" })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText(translateIn("en", "batch.intake.preset")), "");
    expect(screen.getByRole("button", { name: "Download all" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(createBody(api)).toMatchObject({ preset_id: null, use_default_preset: false }));
  });
  it("shows per-row outcomes when every input is rejected and creates nothing", async () => {
    const api = intakeApi().fail("POST", "/projects/p1/batches", { status: 422, code: "VALIDATION_FAILED", details: { items: [
      fx.intakeItem({ index: 0, outcome: "duplicate", source_id: null, existing_source_id: "s9" }),
      fx.intakeItem({ index: 1, outcome: "rejected", source_id: null, error_code: "SOURCE_REFERENCE_INVALID", message: "Not a video link" }),
    ] }, field_errors: { "body.inputs.1": ["Not a video link"] } });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), `${URL1}\nhttps://www.douyin.com/user/x`);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    expect(await within(row(1)).findByText("Already in this project")).toBeVisible();
    expect(within(row(2)).getByText("That link or file is not a valid video source.")).toBeVisible();
    expect(api.calls.some((c) => c.path.endsWith("/start"))).toBe(false);
    expect(location()).toBe("/projects/p1/batches/new");
  });
  it("shows a rejected row's translated reason with the engine's specific cause under it, in Vietnamese", async () => {
    const api = intakeApi().fail("POST", "/projects/p1/batches", { status: 422, code: "VALIDATION_FAILED", details: { items: [
      fx.intakeItem({ index: 0, outcome: "rejected", source_id: null, error_code: "SOURCE_REFERENCE_INVALID", message: "bilibili sources are disabled" }),
    ] }, field_errors: { "body.inputs.0": ["bilibili sources are disabled"] } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api, locale: "vi" });
    await user.type(await screen.findByLabelText(translateIn("vi", "batch.intake.paste")), URL1);
    await user.click(screen.getByRole("button", { name: translateIn("vi", "batch.intake.addLinks") }));
    await user.click(screen.getByRole("button", { name: translateIn("vi", "batch.intake.downloadAll") }));
    const rejected = screen.getByRole("row", { name: translateIn("vi", "batch.intake.rowLabel", { n: 1 }) });
    expect(await within(rejected).findByText(translateIn("vi", "errors.SOURCE_REFERENCE_INVALID"))).toBeVisible();
    expect(within(rejected).getByText("bilibili sources are disabled")).toBeVisible();
  });
  it("marks the row named by a body.inputs field error", async () => {
    const api = intakeApi().fail("POST", "/projects/p1/batches", { status: 422, code: "VALIDATION_FAILED", field_errors: { "body.inputs.1.value": ["Too long"] } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), `${URL1}\nhttps://b23.tv/abc`);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    expect(await within(row(2)).findByText("Too long")).toBeVisible();
  });
  it("navigates to review with the start error when start fails after create", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
      .fail("POST", "/batches/b1/start", { status: 409, code: "INVALID_STATE_TRANSITION", message: "Batch already started" });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/batches/b1"));
  });
  it("keeps an engine start failure labelled as an engine error after navigating to review", async () => {
    const api = intakeApi().on("POST", "/projects/p1/batches", { batch: fx.batchView().batch, items: [fx.intakeItem()] })
      .fail("POST", "/batches/b1/start", { status: 500, code: "INTERNAL_ERROR", message: "worker crashed" });
    const { user, location } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(location()).toBe("/projects/p1/batches/b1"));
    await waitFor(() => expect(screen.getAllByRole("alert").some((a) => a.textContent?.includes("worker crashed"))).toBe(true));
    const alert = screen.getAllByRole("alert").find((a) => a.textContent?.includes("worker crashed"))!;
    expect(alert.querySelector("p")).toHaveTextContent(translateIn("en", "errors.INTERNAL_ERROR"));
    expect(alert.querySelector('[data-slot="engine-detail"]')).toHaveTextContent("worker crashed");
  });

  it("labels the preset by what it fills in", () => {
    expect(translateIn("en", "batch.intake.preset")).toMatch(/fills in/);
    expect(translateIn("vi", "batch.intake.preset")).toMatch(/điền sẵn/);
  });
  it("intake shows a summary of the chosen preset", async () => {
    const api = voiceApi({ extraction_defaults: { mode: "asr" }, render_spec_defaults: { subtitle_box: { x: 0.1, y: 0.7, width: 0.8, height: 0.2 } }, fitting: { max_speed: 1.3 }, auto_run_until: "voiced", separation: "auto" });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await screen.findByLabelText("Paste links");
    expect(screen.queryByRole("region", { name: "This preset fills in" })).toBeNull();
    await addLinkAndPickPreset(user);
    const summary = within(await screen.findByRole("region", { name: "This preset fills in" }));
    expect(summary.getByText("Subtitle source").nextSibling).toHaveTextContent("Speech (ASR)");
    expect(summary.getByText("Subtitle box").nextSibling).toHaveTextContent("Set");
    await waitFor(() => expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).toHaveTextContent("Giọng nữ"));
    expect(summary.getByText("Max speed").nextSibling).toHaveTextContent("1.3×");
    expect(summary.getByText("Runs automatically until").nextSibling).toHaveTextContent("Voice");
    expect(summary.getByText("Music separation").nextSibling).toHaveTextContent("Auto");
  });
  it("says when the preset has no subtitle box or voice", async () => {
    const api = voiceApi({ voice: { provider: "f5", reference_asset_id: null }, render_spec_defaults: { subtitle_box: null } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const summary = within(await screen.findByRole("region", { name: "This preset fills in" }));
    expect(summary.getByText("Subtitle box").nextSibling).toHaveTextContent("Not set (draw it per video)");
    expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).toHaveTextContent("No voice");
  });
  it("intake voice select defaults to the preset voice; changing it sends voice_override", async () => {
    const api = voiceApi();
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(select).toHaveValue("v1"));
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["No voice", "Giọng nữ (preset's voice)", "Giọng nam"]);
    await user.selectOptions(select, "v2");
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api)).toMatchObject({ preset_id: "pr1", voice_override: { voice_id: "v2" } });
  });
  it("keeps showing the picked voice, and sends it, when reading the library again fails", async () => {
    const api = voiceApi();
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    await waitFor(() => expect(within(screen.getByLabelText("Voice sample")).getAllByRole("option").length).toBeGreaterThan(1));
    await user.selectOptions(screen.getByLabelText("Voice sample"), "v2");
    const reads = api.calls.filter((c) => c.path === "/voices").length;
    api.fail("GET", "/voices", { status: 500, code: "INTERNAL_ERROR", message: "down" });
    act(() => useConnectionStore.setState((s) => ({ generation: s.generation + 1 })));
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/voices").length).toBeGreaterThan(reads));
    await waitFor(() => expect(screen.getByLabelText("Voice sample")).toHaveValue("v2"));
    expect(screen.queryByText(/The batch will use the preset's voice/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(createBody(api)).toMatchObject({ voice_override: { voice_id: "v2" } }));
  });
  it("sends no voice_override while the preset's own voice stays selected", async () => {
    const api = voiceApi();
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(select).toHaveValue("v1"));
    await user.selectOptions(select, "v2");
    await user.selectOptions(select, "v1");                                       // back to the preset's voice
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api)).not.toHaveProperty("voice_override");
  });
  it("\"Không có giọng\" sends voice_id null", async () => {
    const api = voiceApi();
    const { user } = renderApp({ route: "/projects/p1/batches/new", api, locale: "vi" });
    await user.type(await screen.findByLabelText(translateIn("vi", "batch.intake.paste")), URL1);
    await user.click(screen.getByRole("button", { name: translateIn("vi", "batch.intake.addLinks") }));
    await waitFor(() => expect(screen.getByRole("option", { name: "Douyin 9:16" })).toBeInTheDocument());
    await user.selectOptions(screen.getByLabelText(translateIn("vi", "batch.intake.preset")), "pr1");
    const select = await screen.findByLabelText(translateIn("vi", "batch.intake.voice"));
    await waitFor(() => expect(select).toHaveValue("v1"));
    await user.selectOptions(select, translateIn("vi", "batch.intake.voiceNone"));
    expect(translateIn("vi", "batch.intake.voiceNone")).toBe("Không có giọng");
    await user.click(screen.getByRole("button", { name: translateIn("vi", "batch.intake.downloadAll") }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api).voice_override).toEqual({ voice_id: null });
  });
  it("picking a voice for a preset that has none sends that voice", async () => {
    const api = voiceApi({ voice: { provider: "f5", reference_asset_id: null } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(within(select).getAllByRole("option")).toHaveLength(3));
    expect(select).toHaveValue("");
    await user.selectOptions(select, "v1");
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api).voice_override).toEqual({ voice_id: "v1" });
  });
  it("forgets the voice choice when the preset changes", async () => {
    const api = voiceApi().on("GET", "/presets", [fx.preset({ id: "pr1", name: "Douyin 9:16", voice: { provider: "f5", reference_asset_id: "v1" } }), fx.preset({ id: "pr2", name: "Bilibili", voice: { provider: "f5", reference_asset_id: "v2" } })]);
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(select).toHaveValue("v1"));
    await user.selectOptions(select, "");
    await user.selectOptions(screen.getByLabelText(translateIn("en", "batch.intake.preset")), "pr2");
    await waitFor(() => expect(screen.getByLabelText("Voice sample")).toHaveValue("v2"));
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api)).toMatchObject({ preset_id: "pr2" });
    expect(createBody(api)).not.toHaveProperty("voice_override");
  });
  it("no preset → no voice select, no voice_override", async () => {
    const api = voiceApi();
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await user.type(await screen.findByLabelText("Paste links"), URL1);
    await user.click(screen.getByRole("button", { name: "Add links" }));
    await waitFor(() => expect(screen.getByRole("option", { name: "Douyin 9:16" })).toBeInTheDocument());
    expect(screen.queryByLabelText("Voice sample")).toBeNull();
    expect(screen.queryByRole("region", { name: "This preset fills in" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api)).not.toHaveProperty("voice_override");
  });
  it("clone engine + auto-run + no voice shows the warning", async () => {
    const api = voiceApi({ voice: { provider: "f5", reference_asset_id: null }, auto_run_until: "voiced" });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    expect(await screen.findByText("The voice step will stop until you choose a voice for each video")).toBeVisible();
    // Choosing a voice for the batch removes the reason to warn.
    await waitFor(() => expect(within(screen.getByLabelText("Voice sample")).getAllByRole("option")).toHaveLength(3));
    await user.selectOptions(screen.getByLabelText("Voice sample"), "v1");
    expect(screen.queryByText(/voice step will stop/)).toBeNull();
  });
  it("warns when \"No voice\" is picked over the preset's voice", async () => {
    const api = voiceApi({ auto_run_until: "preview_rendered" });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(select).toHaveValue("v1"));
    expect(screen.queryByText(/voice step will stop/)).toBeNull();
    await user.selectOptions(select, "");
    expect(await screen.findByText(/voice step will stop/)).toBeVisible();
  });
  it("does not warn without auto-run through voice, or on an engine that needs no clip", async () => {
    const stop = voiceApi({ voice: { provider: "f5", reference_asset_id: null }, auto_run_until: "extracted" });
    const first = renderApp({ route: "/projects/p1/batches/new", api: stop });
    await addLinkAndPickPreset(first.user);
    await screen.findByLabelText("Voice sample");
    expect(screen.queryByText(/voice step will stop/)).toBeNull();
    first.unmount();
    const plain = voiceApi({ voice: { provider: "azure", reference_asset_id: null }, auto_run_until: "voiced" })
      .on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "azure", role: "tts", adapter: "azure", capabilities: { local: false, requires_key: true, requires_reference: false } })] });
    const second = renderApp({ route: "/projects/p1/batches/new", api: plain });
    await addLinkAndPickPreset(second.user);
    await screen.findByLabelText("Voice sample");
    expect(screen.queryByText(/voice step will stop/)).toBeNull();
  });
  it("still creates the batch with the preset's voice when the voice library cannot be loaded", async () => {
    const api = voiceApi().fail("GET", "/voices", { status: 500, code: "INTERNAL_ERROR", message: "boom" });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    expect(await screen.findByText("Could not load the voice library. The batch will use the preset's voice.")).toBeVisible();
    expect(screen.queryByLabelText("Voice sample")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api)).not.toHaveProperty("voice_override");
  });
  it("shows a loading voice as loading, not as no voice, and keeps it selected", async () => {
    const api = voiceApi();
    const voices = api.defer("GET", "/voices");
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const summary = within(await screen.findByRole("region", { name: "This preset fills in" }));
    expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).toHaveTextContent("Loading…");
    expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).not.toHaveTextContent("No voice");
    expect(screen.getByLabelText("Voice sample")).toHaveValue("v1");
    voices.resolve([voice(), voice({ id: "v2", name: "Giọng nam" })]);
    await waitFor(() => expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).toHaveTextContent("Giọng nữ"));
  });
  it("a preset voice deleted from the library is shown as removed; keeping it sends no override, \"No voice\" sends null", async () => {
    const api = voiceApi({ voice: { provider: "f5", reference_asset_id: "gone" } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const summary = within(await screen.findByRole("region", { name: "This preset fills in" }));
    await waitFor(() => expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).toHaveTextContent("Voice removed from the library"));
    const select = screen.getByLabelText("Voice sample");
    await waitFor(() => expect(select).toBeEnabled());
    expect(select).toHaveValue("gone");
    expect(within(select).getByRole("option", { name: "Voice removed from the library" })).toHaveValue("gone");
    expect(screen.queryByText(/voice step will stop/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api)).not.toHaveProperty("voice_override");
  });
  it("sends voice_id null when \"No voice\" is chosen over an unresolvable preset voice", async () => {
    const api = voiceApi({ voice: { provider: "f5", reference_asset_id: "gone" } });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const select = await screen.findByLabelText("Voice sample");
    await waitFor(() => expect(select).toBeEnabled());
    await user.selectOptions(select, "");
    await user.click(screen.getByRole("button", { name: "Download all" }));
    await waitFor(() => expect(api.calls.some((c) => c.path === "/projects/p1/batches")).toBe(true));
    expect(createBody(api).voice_override).toEqual({ voice_id: null });
  });
  it("does not call the preset voice \"No voice\" when the library failed to load", async () => {
    const api = voiceApi().fail("GET", "/voices", { status: 500, code: "INTERNAL_ERROR", message: "boom" });
    const { user } = renderApp({ route: "/projects/p1/batches/new", api });
    await addLinkAndPickPreset(user);
    const summary = within(await screen.findByRole("region", { name: "This preset fills in" }));
    await waitFor(() => expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).toHaveTextContent("Voice library not loaded"));
    expect(summary.getByText("Voice", { selector: "dt" }).nextSibling).not.toHaveTextContent("No voice");
  });
});
