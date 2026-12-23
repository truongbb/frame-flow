import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import type { StoreApi } from "zustand";
import { BridgeProvider } from "@/app/providers";
import { useMediaUrl } from "@/features/editor/preview/useMediaUrl";
import { createEditorStore } from "@/features/editor/store";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import { patchSegment } from "@/features/editor/model";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { linkSubtitleMask } from "@/features/sources/video-setup-model";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { StudioProvider } from "@/features/studio/StudioContext";
import { StageActions } from "@/features/studio/StageActions";
import { AudioPanel } from "@/features/studio/panels/AudioPanel";
import { createStudioStore, type StudioState } from "@/features/studio/studio-store";
import { useConnectionStore } from "@/lib/connection-store";
import type { EditorSaveRequest, EditorState, SetupPut, WorkflowMode } from "@/lib/api/types";
import type { MockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePlayablePreview, fixturePreview } from "../editor/fixtures";
import { renderStudio, studioApi } from "./support";

vi.mock("@/features/editor/preview/useMediaUrl", () => ({ useMediaUrl: vi.fn() }));

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.12 };
const SHA = "a".repeat(64);
type Voice = NonNullable<EditorState["localization_settings"]>["voice"];
type VoiceTrack = EditorState["dependencies"]["voice_track"];

const withBox = () => linkSubtitleMask({ ...structuredClone(DEFAULT_RENDER_SPEC), subtitle_box: BOX }, () => "cover");
/** Localization settings whose voice has `voice`'s fields. */
const localization = (voice: Partial<Voice>): NonNullable<EditorState["localization_settings"]> => {
  const base = fixtureEditorState().localization_settings!;
  return { ...base, voice: { ...base.voice, ...voice } };
};
const dependencies = (o: Partial<EditorState["dependencies"]>) => ({ ...fixtureEditorState().dependencies, ...o });
const track = (o: Partial<VoiceTrack>) => ({ dependencies: dependencies({ voice_track: { engine_changed: false, state: "stale", artifact_id: "old-track", ...o } }) });
const inMode = (mode: WorkflowMode) => ({ workflow_mode: mode, effective_workflow_mode: mode });
const calls = (api: MockApi, method: string, path: string) => api.calls.filter((c) => c.method === method && c.path === path);

/** An engine that keeps what Save, the reference upload and its removal write, one revision per write. */
function liveApi(o: NonNullable<Parameters<typeof studioApi>[0]> = {}) {
  let editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null, render_spec: withBox(), ...o.editor });
  const api = studioApi({ ...o, editor });
  const next = (patch: Partial<EditorState>) => { editor = { ...editor, ...patch, editor_revision: editor.editor_revision + 1 }; };
  const setVoice = (voice: Partial<Voice>) => {
    const base = editor.localization_settings ?? localization({ provider: "f5" });
    next({ localization_settings: { ...base, voice: { ...base.voice, ...voice } } });
    return { editor_revision: editor.editor_revision, localization_settings: editor.localization_settings };
  };
  api.on("GET", "/sources/s1/editor", () => editor)
    .on("GET", "/sources/s1/preview", () => (o.preview === "playable" ? fixturePlayablePreview(editor) : fixturePreview(editor)))
    .on("PUT", "/sources/s1/setup", (b: unknown) => {
      const body = b as SetupPut;
      next({ render_spec: body.render_spec, localization_settings: body.localization_settings ?? null });
      return { editor_revision: editor.editor_revision, extraction_config_revision: 1, render_spec_revision: editor.editor_revision,
        render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
    })
    .on("PUT", "/sources/s1/editor", (b: unknown) => {
      const body = b as EditorSaveRequest;
      next({ render_spec: body.render_spec ?? editor.render_spec, localization_settings: body.localization_settings ?? editor.localization_settings });
      return { state: editor, id_map: {} };
    })
    .on("POST", "/sources/s1/voice-reference", (b: unknown) =>
      setVoice({ reference_artifact_id: "voice-ref", reference_text: String((b as FormData).get("transcript")), reference_sha256: SHA }))
    .on("DELETE", "/sources/s1/voice-reference?expected_editor_revision=4", () =>
      setVoice({ reference_artifact_id: null, reference_text: null, reference_sha256: null }));
  return { api, editor: () => editor };
}

/** The Audio panel and the stage actions over loaded stores, so a test can read and block the studio. */
async function renderPanel(api: MockApi) {
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1"), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  const player = { current: null as VideoCanvasHandle | null };
  const value = { api, projectId: "p1", sourceId: "s1", studio, editor, player, panel: "audio" as const, setPanel: () => undefined };
  const view = render(<BridgeProvider native={createFakeNative()}><MemoryRouter><StudioProvider value={value}>
    <StageActions /><AudioPanel />
  </StudioProvider></MemoryRouter></BridgeProvider>);
  return { ...view, studio, editor, user: userEvent.setup() };
}

type Blocker = "saving" | "busy" | "a video action starting" | "AI running";
/** Puts the studio in one of the states where the store drops a voice action. */
function block(studio: StoreApi<StudioState>, blocker: Blocker) {
  const st = studio.getState();
  act(() => studio.setState(blocker === "saving" ? { saving: true } : blocker === "busy" ? { busy: true }
    : blocker === "AI running" ? { detail: { ...st.detail!, workflow_status: "ai_running" } } : { video: { ...st.video, busy: "preview" } }));
}

const openPanel = (user: UserEvent, name: string) => user.click(screen.getByRole("button", { name }));
const save = (user: UserEvent) => user.click(screen.getByRole("button", { name: "Save" }));
const clip = () => new File(["wav"], "voice.wav", { type: "audio/wav" });
const endJob = (o: Parameters<typeof fx.jobView>[0]) =>
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ kind: "tts", revision: 5, ...o })); });

beforeEach(() => {
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); localStorage.clear();
  vi.mocked(useMediaUrl).mockImplementation(() => ({ url: "blob:ok", error: null, renew: vi.fn() }));
});

describe("audio panel: mix", () => {
  it("disables separated modes without separation and keeps voice/original volumes independent", async () => {   // port inspector-components.test.tsx
    const { studio } = await renderPanel(studioApi({ preview: "playable", editor: { dependencies: dependencies({ separation: "missing" }) } }));
    expect(screen.getByRole("option", { name: "Background only" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "Background + vocals" })).toBeDisabled();
    expect(screen.getByText("Background modes require separated audio.")).toBeVisible();
    fireEvent.keyDown(screen.getByRole("slider", { name: "Original volume" }), { key: "Home" });
    expect(studio.getState().spec().audio).toMatchObject({ original_volume: 0, voice_volume: 1 });
    studio.getState().dispose();
  });
  it("reveals vocals volume only for background plus vocals when separation is ready", async () => {   // port inspector-components.test.tsx
    const { studio, user } = await renderPanel(studioApi({ preview: "playable", editor: { dependencies: dependencies({ separation: "ready" }) } }));
    expect(screen.queryByRole("slider", { name: "Vocals volume" })).toBeNull();
    await user.selectOptions(screen.getByLabelText("Music mode"), "background_plus_vocals");
    expect(screen.getByRole("slider", { name: "Vocals volume" })).toBeVisible();
    studio.getState().dispose();
  });
  it("offers the separated modes before processing, when separation has not run yet", async () => {
    const { studio, user } = await renderPanel(studioApi({ preview: "none", editor: { dependencies: dependencies({ separation: "missing" }) } }));
    await user.selectOptions(screen.getByLabelText("Music mode"), "background_only");
    expect(studio.getState().spec().audio.music_mode).toBe("background_only");
    studio.getState().dispose();
  });
  it.each(["saving", "busy", "AI running"] as const)("disables the volume sliders while %s", async (blocker) => {
    const { studio } = await renderPanel(studioApi({ preview: "playable" }));
    const slider = screen.getByRole("slider", { name: "Voice volume" });
    expect(slider).not.toHaveAttribute("data-disabled");
    block(studio, blocker);
    expect(slider).toHaveAttribute("data-disabled");
    studio.getState().dispose();
  });
});

describe("audio panel: voice", () => {
  it("overrides the voice engine per video and saves it with Save setup", async () => {   // port video-setup.test.tsx
    const { api } = liveApi({ editor: { localization_settings: localization({ provider: "vizip" }) } });
    api.on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: null, max_turns: 40, max_repairs: 5, voice_engine: "vizip" })
      .on("GET", "/voice-engines", { engines: [
        { engine: "vizip", status: "ready", detail: null }, { engine: "f5", status: "ready", detail: null },
        { engine: "vieneu", status: "not_installed", detail: "Chưa cài VieNeu-TTS" }] })
      .on("PUT", "/sources/s1/voice-engine", { voice_engine: "vieneu", effective_voice_engine: "vieneu" });
    const { user } = renderStudio({ api, panel: "audio" });
    const select = await screen.findByLabelText("Voice engine");
    expect(screen.queryByLabelText("Voice provider")).not.toBeInTheDocument();
    expect(select).toHaveValue("");
    expect(await screen.findByRole("option", { name: "Follow Settings (ViZipVoice)" })).toBeInTheDocument();
    expect(await screen.findByText("Ready")).toBeVisible();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.selectOptions(select, "VieNeu-TTS");
    expect(await screen.findByText("Not installed")).toBeVisible();
    expect(screen.getByText("Chưa cài VieNeu-TTS")).toBeVisible();                     // engine text, shown as received
    expect(screen.getByRole("link", { name: "Open Models" })).toHaveAttribute("href", "/settings?section=models");
    expect(calls(api, "PUT", "/sources/s1/voice-engine")).toHaveLength(0);
    await save(user);
    await waitFor(() => expect(calls(api, "PUT", "/sources/s1/voice-engine").map((c) => c.body)).toEqual([{ voice_engine: "vieneu" }]));
  });
  it("does not send the engine when it was not changed", async () => {   // port video-setup.test.tsx
    const { api } = liveApi({ editor: { localization_settings: localization({ provider: "f5" }) } });
    const { user } = renderStudio({ api, panel: "audio" });
    await screen.findByLabelText("Voice engine");
    await user.selectOptions(screen.getByLabelText("Music mode"), "background_only");
    await save(user);
    await waitFor(() => expect(calls(api, "PUT", "/sources/s1/setup")).toHaveLength(1));
    expect(await screen.findByText("Saved")).toBeVisible();
    expect(calls(api, "PUT", "/sources/s1/voice-engine")).toHaveLength(0);
  });
  it("keeps engine selection usable without a status when the engine probe fails", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ detail: inMode("ai_auto"), editor: { localization_settings: localization({ provider: "vizip" }) } });
    api.fail("GET", "/voice-engines", { status: 500, code: "INTERNAL", message: "probe failed" })
      .on("PUT", "/sources/s1/voice-engine", { voice_engine: "vieneu", effective_voice_engine: "vieneu" });
    const { user } = renderStudio({ api, panel: "audio" });
    const select = await screen.findByLabelText("Voice engine");
    expect(select).toBeEnabled();
    expect(select).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByText("Ready")).not.toBeInTheDocument();
    expect(screen.queryByText("Not installed")).not.toBeInTheDocument();
    await user.selectOptions(select, "vieneu");
    await waitFor(() => expect(calls(api, "PUT", "/sources/s1/voice-engine")[0]?.body).toEqual({ voice_engine: "vieneu" }));
  });
  it("shows the engine picker in AI auto mode too", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ detail: inMode("ai_auto"), editor: { localization_settings: localization({ provider: "vizip" }) } });
    api.on("PUT", "/sources/s1/voice-engine", { voice_engine: "f5", effective_voice_engine: "f5" });
    const { user } = renderStudio({ api, panel: "audio" });
    await user.selectOptions(await screen.findByLabelText("Voice engine"), "F5");
    // AI auto has no Save step for it: the choice applies at once.
    await waitFor(() => expect(calls(api, "PUT", "/sources/s1/voice-engine")[0]?.body).toEqual({ voice_engine: "f5" }));
  });
  it("shows the engine picker in AI review mode inside the Giọng group", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ detail: inMode("ai_review"), editor: { localization_settings: localization({ provider: "vizip" }) } });
    renderStudio({ api, panel: "audio" });
    const group = within(await screen.findByRole("region", { name: "Voice" }));
    expect(group.getByLabelText("Voice engine")).toBeInTheDocument();
    expect(group.getByText("The AI will check and fix this.")).toBeVisible();
  });
  it("keeps the provider select for an Azure voice", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ editor: { localization_settings: localization({ provider: "azure" }) } });
    const { user } = renderStudio({ api, panel: "audio" });
    const select = await screen.findByLabelText("Voice provider");
    expect(select).toHaveValue("azure");
    expect(screen.queryByLabelText("Voice engine")).not.toBeInTheDocument();
    expect(screen.queryByText("The AI will check and fix this.")).toBeNull();
    await user.selectOptions(select, await screen.findByRole("option", { name: "tts-test" }));
    expect(screen.getByLabelText("Voice provider")).toHaveValue("tts-test");
  });
  it("disables the engine picker while a video action starts, when AI auto would drop the choice", async () => {
    const { studio } = await renderPanel(studioApi({ detail: inMode("ai_auto"), editor: { localization_settings: localization({ provider: "f5" }) } }));
    expect(screen.getByLabelText("Voice engine")).toBeEnabled();
    block(studio, "a video action starting");
    expect(screen.getByLabelText("Voice engine")).toBeDisabled();
    studio.getState().dispose();
  });
  it("edits the voice ids, the glossary and the voice timing", async () => {
    const { studio, user } = await renderPanel(studioApi({ preview: "playable" }));
    const settings = () => studio.getState().localization()!;
    await user.type(screen.getByLabelText("Voice model"), "-2");
    expect(settings().voice.model).toBe("default-2");
    await user.click(screen.getByRole("button", { name: "Add term" }));
    await user.type(screen.getByLabelText("Chinese term 1"), "抖音");
    expect(screen.getByRole("alert")).toHaveTextContent("Glossary terms must be unique and non-empty");
    expect(settings().translation_profile.glossary).toEqual({});
    await user.type(screen.getByLabelText("Vietnamese term 1"), "Douyin");
    expect(settings().translation_profile.glossary).toEqual({ 抖音: "Douyin" });
    expect(screen.queryByRole("alert")).toBeNull();
    const speed = screen.getByLabelText("Max voice speed");
    fireEvent.change(speed, { target: { value: "1.8" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Max voice speed must be between 1.0 and 1.5");
    expect(settings().fitting.max_speed).toBe(1.2);
    fireEvent.change(speed, { target: { value: "1.35" } });
    expect(settings().fitting.max_speed).toBe(1.35);
    await user.click(screen.getByLabelText("Borrow gaps between sentences"));
    await user.click(screen.getByLabelText("Automatically shorten long translations"));
    expect(settings().fitting).toMatchObject({ allow_gap_borrow: false, auto_shorten: false });
    studio.getState().dispose();
  });
  it("goes back to the kept max voice speed when an invalid one is left", async () => {
    const { studio } = await renderPanel(studioApi({ preview: "playable" }));
    const speed = screen.getByLabelText("Max voice speed");
    fireEvent.change(speed, { target: { value: "1.8" } });
    expect(screen.getByRole("alert")).toBeInTheDocument();
    fireEvent.blur(speed);
    expect(speed).toHaveValue(1.2);
    expect(screen.queryByRole("alert")).toBeNull();
    studio.getState().dispose();
  });
  it("shows the server's glossary again when the draft is discarded", async () => {
    const { studio, user } = await renderPanel(studioApi({ preview: "playable" }));
    await user.click(screen.getByRole("button", { name: "Add term" }));
    await user.type(screen.getByLabelText("Chinese term 1"), "抖音");
    await user.type(screen.getByLabelText("Vietnamese term 1"), "Douyin");
    act(() => studio.getState().discardAll());
    expect(screen.queryByLabelText("Chinese term 1")).toBeNull();
    studio.getState().dispose();
  });
  it("is in Vietnamese when the app is", async () => {
    const { api } = liveApi({ editor: { localization_settings: localization({ provider: "f5" }) } });
    renderStudio({ api, panel: "audio", locale: "vi" });
    expect(await screen.findByLabelText("Engine giọng")).toBeInTheDocument();
    for (const name of ["Trộn âm thanh", "Giọng đọc", "Giọng mẫu", "Track giọng đọc"]) expect(screen.getByRole("region", { name })).toBeInTheDocument();
  });
});

describe("audio panel: reference voice", () => {
  it("saves other settings while an untranscribed reference clip waits, then imports its SRT transcript", async () => {   // port video-setup.test.tsx
    const { api } = liveApi();
    const { user } = renderStudio({ api, panel: "audio" });
    await user.upload(await screen.findByLabelText("Reference clip (3–15 s)"), clip());
    expect(screen.getByText("voice.wav — type exactly what the clip says to save it.")).toBeVisible();
    await openPanel(user, "Text style");
    fireEvent.change(screen.getByLabelText("Subtitle size (px)"), { target: { value: "72" } });
    await save(user);
    await waitFor(() => expect(calls(api, "PUT", "/sources/s1/setup")).toHaveLength(1));
    expect(calls(api, "POST", "/sources/s1/voice-reference")).toHaveLength(0);
    await openPanel(user, "Audio & voice");
    expect(await screen.findByText("voice.wav — type exactly what the clip says to save it.")).toBeVisible();   // the clip still waits
    const transcript = new File(["srt"], "voice.srt", { type: "text/plain" });
    Object.defineProperty(transcript, "text", { value: async () => "1\n00:00:00,000 --> 00:00:02,000\nXin chào các bạn" });
    await waitFor(() => expect(screen.getByLabelText("Reference transcript file")).toBeEnabled());
    await user.upload(screen.getByLabelText("Reference transcript file"), transcript);
    await waitFor(() => expect(screen.getByLabelText("What the clip says")).toHaveValue("Xin chào các bạn"));
    await save(user);
    expect(await screen.findByLabelText("Play reference voice")).toBeVisible();
    const posts = calls(api, "POST", "/sources/s1/voice-reference");
    expect(posts).toHaveLength(1);
    expect((posts[0].body as FormData).get("transcript")).toBe("Xin chào các bạn");
  });
  it("requires a saved reference voice before starting local F5", async () => {   // port video-setup.test.tsx
    const { api } = liveApi({ editor: { localization_settings: localization({ provider: "f5", reference_artifact_id: null }) } });
    renderStudio({ api, panel: "audio" });
    expect(await screen.findByText("Add and save a reference voice (clip + what it says) before starting local voice cloning.")).toBeVisible();
    expect(calls(api, "POST", "/sources/s1/start")).toHaveLength(0);
  });
  it("saves a selected reference clip together with setup and restores it after reopening", async () => {   // port video-setup.test.tsx
    const { api } = liveApi();
    api.on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "tts", role: "tts", adapter: "fake_tts",
      capabilities: { voices: [{ voice_id: "vi-1", label: "Voice one", gender: "female" }, { voice_id: "vi-2", label: "Voice two", gender: "male" }] } })] });
    const app = renderStudio({ api, panel: "audio" });
    await app.user.upload(await screen.findByLabelText("Reference clip (3–15 s)"), clip());
    expect(screen.getByLabelText("Play the new reference clip")).toBeInTheDocument();
    await app.user.type(screen.getByLabelText("What the clip says"), "Xin chào các bạn");
    expect(screen.getByText("voice.wav — will be saved with Save.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Save reference voice" })).toBeNull();   // only AI auto saves it at once
    await app.user.selectOptions(await screen.findByLabelText("Voice", { selector: "select" }), "vi-2");
    await save(app.user);
    expect(await screen.findByLabelText("Play reference voice")).toBeVisible();
    const posts = calls(api, "POST", "/sources/s1/voice-reference");
    expect(posts).toHaveLength(1);
    const form = posts[0].body as FormData;
    expect(form.get("expected_editor_revision")).toBe("5");                                // the setup PUT's revision
    expect(form.get("transcript")).toBe("Xin chào các bạn");
    expect(form.get("file")).toBeInstanceOf(File);
    app.unmount();
    renderStudio({ api, panel: "audio" });
    expect(await screen.findByLabelText("Play reference voice")).toBeVisible();
    expect(screen.getByText("“Xin chào các bạn”")).toBeVisible();
    expect(await screen.findByLabelText("Voice", { selector: "select" })).toHaveValue("vi-2");
  });
  it("lets AI auto save a reference beside the engine before starting, without manual setup", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ detail: inMode("ai_auto"), editor: { localization_settings: null, render_spec: structuredClone(DEFAULT_RENDER_SPEC) } });
    const { user } = renderStudio({ api, panel: "ai" });
    expect(await screen.findByRole("button", { name: "Start" })).toBeDisabled();
    await openPanel(user, "Audio & voice");
    expect(screen.getByLabelText("Voice engine")).toBeInTheDocument();
    await user.upload(screen.getByLabelText("Reference clip (3–15 s)"), clip());
    await user.type(screen.getByLabelText("What the clip says"), "Xin chào");
    await user.click(screen.getByRole("button", { name: "Save reference voice" }));
    expect(await screen.findByText("“Xin chào”")).toBeInTheDocument();
    const form = calls(api, "POST", "/sources/s1/voice-reference")[0].body as FormData;
    expect(form.get("expected_editor_revision")).toBe("4");
    expect(form.get("transcript")).toBe("Xin chào");
    expect(calls(api, "PUT", "/sources/s1/setup")).toHaveLength(0);
    await openPanel(user, "AI");
    await waitFor(() => expect(screen.getByRole("button", { name: "Start" })).toBeEnabled());
  });
  it("keeps the video's reference visible when changing the AI auto engine", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ detail: inMode("ai_auto"), editor: { localization_settings: localization({
      provider: "f5", reference_artifact_id: "ref-1", reference_sha256: SHA, reference_text: "Giọng Demo" }) } });
    api.on("PUT", "/sources/s1/voice-engine", { voice_engine: "vieneu", effective_voice_engine: "vieneu" });
    const { user } = renderStudio({ api, panel: "audio" });
    await user.selectOptions(await screen.findByLabelText("Voice engine"), "vieneu");
    await waitFor(() => expect(calls(api, "PUT", "/sources/s1/voice-engine")).toHaveLength(1));
    expect(screen.getByText("“Giọng Demo”")).toBeInTheDocument();
    expect(screen.queryByText(/Add and save a reference voice/)).toBeNull();
    expect(screen.getByLabelText("Replace with a new clip (3–15 s)")).toBeInTheDocument();
  });
  const withLibrary = (api: MockApi, asset: object = {}) => api
    .on("GET", "/presets", [fx.preset({ id: "demo", name: "Demo", voice: { provider: "f5", model: "default", voice_id: "default", reference_asset_id: "asset-1" } })])
    .on("GET", "/presets/demo/assets", [{ id: "asset-1", kind: "voice_reference", transcript: "Mẫu trong thư viện", needs_replacement: false, ...asset }])
    .on("GET", "/presets/demo/assets/asset-1/content", new Blob(["wav"], { type: "audio/wav" }));
  it("loads the chosen library audio and transcript before saving it for this video", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ detail: inMode("ai_auto"), editor: { localization_settings: localization({ provider: "vizip" }) } });
    withLibrary(api);
    const { user } = renderStudio({ api, panel: "audio" });
    const demo = await screen.findByRole("option", { name: "Demo" });
    await user.selectOptions(screen.getByLabelText("Choose a voice from the library"), demo);
    await waitFor(() => expect(screen.getByLabelText("What the clip says")).toHaveValue("Mẫu trong thư viện"));
    expect(screen.getByLabelText("Choose a voice from the library")).toHaveValue("demo");
    expect(screen.getByLabelText("Play the new reference clip")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save reference voice" })).toBeEnabled();
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);
    // A clip of the user's own replaces the library pick.
    await user.upload(screen.getByLabelText("Reference clip (3–15 s)"), clip());
    expect(screen.getByLabelText("Choose a voice from the library")).toHaveValue("");
  });
  it("restores the selected library voice after reopening Setup", async () => {   // port video-setup-modes.test.tsx
    const { api } = liveApi({ editor: { localization_settings: localization({
      provider: "f5", reference_artifact_id: "project-copy", reference_sha256: SHA, reference_text: "Mẫu trong thư viện" }) } });
    withLibrary(api, { sha256: SHA });
    renderStudio({ api, panel: "audio" });
    const select = await screen.findByLabelText("Choose a voice from the library");
    await waitFor(() => expect(select).toHaveValue("demo"));
  });
  it("says when a library voice has to be replaced first", async () => {
    const { api } = liveApi();
    withLibrary(api, { needs_replacement: true });
    const { user } = renderStudio({ api, panel: "audio" });
    const demo = await screen.findByRole("option", { name: "Demo" });
    await user.selectOptions(screen.getByLabelText("Choose a voice from the library"), demo);
    expect(await screen.findByText(/This library voice needs replacing/)).toBeVisible();
    expect(screen.getByLabelText("What the clip says")).toHaveValue("");
  });
  const saved = { localization_settings: localization({ provider: "f5", reference_artifact_id: "ref-1", reference_sha256: SHA, reference_text: "Giọng Demo" }) };
  it.each(["none", "playable"] as const)("removes the reference voice and keeps working on the new revision (preview %s)", async (preview) => {
    const { api } = liveApi({ preview, editor: saved });
    const { user } = renderStudio({ api, panel: "audio" });
    await user.click(await screen.findByRole("button", { name: "Remove reference" }));
    expect(await screen.findByText(/Add and save a reference voice/)).toBeVisible();
    expect(screen.queryByText("“Giọng Demo”")).toBeNull();
    // The removal wrote revision 5; the next edit saves on it instead of running into a conflict.
    await waitFor(() => expect(screen.getByLabelText("Music mode")).toBeEnabled());
    await user.click(screen.getByLabelText("Borrow gaps between sentences"));
    await save(user);
    const path = preview === "playable" ? "/sources/s1/editor" : "/sources/s1/setup";
    await waitFor(() => expect(calls(api, "PUT", path)).toHaveLength(1));
    const body = calls(api, "PUT", path)[0].body as EditorSaveRequest;
    expect(body.expected_editor_revision).toBe(5);
    expect(body.localization_settings?.voice.reference_artifact_id).toBeNull();
    expect(await screen.findByText("Saved")).toBeVisible();
  });
  it("removes the reference only from a saved video", async () => {
    const { api } = liveApi({ editor: saved });
    const { user } = renderStudio({ api, panel: "audio" });
    const remove = await screen.findByRole("button", { name: "Remove reference" });
    expect(remove).toBeEnabled();
    await user.selectOptions(screen.getByLabelText("Music mode"), "background_only");
    expect(remove).toBeDisabled();
    expect(screen.getByText("Save your changes before removing the reference voice.")).toBeVisible();
  });
  it("shows why the reference could not be removed, once, and keeps it", async () => {
    const { api } = liveApi({ editor: saved });
    api.fail("DELETE", "/sources/s1/voice-reference?expected_editor_revision=4", { status: 500, code: "ODD_CODE", message: "disk is full" });
    const { studio, user } = await renderPanel(api);
    await user.click(screen.getByRole("button", { name: "Remove reference" }));
    expect(await screen.findByText("disk is full")).toBeVisible();
    expect(studio.getState().error).toBeNull();
    expect(screen.getByText("“Giọng Demo”")).toBeVisible();
    studio.getState().dispose();
  });
  it("flags a conflict when the video changed elsewhere before the removal", async () => {
    const { api } = liveApi({ editor: saved });
    api.fail("DELETE", "/sources/s1/voice-reference?expected_editor_revision=4", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 9 } });
    const { studio, user } = await renderPanel(api);
    await user.click(screen.getByRole("button", { name: "Remove reference" }));
    await waitFor(() => expect(studio.getState().setup.conflict).toBe(true));
    expect(screen.getByRole("button", { name: "Remove reference" })).toBeDisabled();
    studio.getState().dispose();
  });
  it("keeps the other unsaved edits when AI auto saves the reference at once", async () => {
    const { api } = liveApi({ preview: "playable", detail: inMode("ai_auto"), editor: { localization_settings: localization({ provider: "f5" }) } });
    const { studio, editor, user } = await renderPanel(api);
    fireEvent.keyDown(screen.getByRole("slider", { name: "Original volume" }), { key: "Home" });
    await user.click(screen.getByLabelText("Borrow gaps between sentences"));
    await user.upload(screen.getByLabelText("Reference clip (3–15 s)"), clip());
    await user.type(screen.getByLabelText("What the clip says"), "Xin chào");
    await user.click(screen.getByRole("button", { name: "Save reference voice" }));
    expect(await screen.findByText("“Xin chào”")).toBeInTheDocument();
    const draft = editor.getState().history!.present;
    expect(draft.expected_editor_revision).toBe(5);
    expect(draft.render_spec.audio.original_volume).toBe(0);
    expect(draft.localization_settings).toMatchObject({ fitting: { allow_gap_borrow: false }, voice: { reference_artifact_id: "voice-ref" } });
    expect(editor.getState().conflict).toBeNull();
    studio.getState().dispose();
  });
});

describe("audio panel: voice track", () => {
  it("retries a voice track that failed to load", async () => {
    const media = { url: null, error: new Error("gone"), renew: vi.fn() };
    vi.mocked(useMediaUrl).mockImplementation(() => media);
    const { user } = renderStudio({ api: studioApi({ preview: "playable", editor: track({ artifact_id: "vt1", state: "current" }) }), panel: "audio" });
    expect(await screen.findByText("Voice audio could not be loaded.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry audio" }));
    expect(media.renew).toHaveBeenCalledTimes(1);
  });
  it("plays the current voice track", async () => {
    const { studio } = await renderPanel(studioApi({ preview: "playable", editor: track({ artifact_id: "vt1", state: "current" }) }));
    expect(screen.getByLabelText("Full voice track")).toHaveAttribute("src", "blob:ok");
    expect(screen.queryByRole("button", { name: "Rebuild voice track" })).toBeNull();
    studio.getState().dispose();
  });
  it("saves pending edits then rebuilds a stale track from existing audio without requesting synthesis", async () => {   // port inspector-components.test.tsx
    const { api } = liveApi({ preview: "playable", editor: track({}) });
    const pending = api.defer("POST", "/sources/s1/voice");
    const { studio, editor, user } = await renderPanel(api);
    act(() => editor.getState().apply((d) => patchSegment(d, "a", { voice_enabled: false })));
    await user.click(screen.getByRole("button", { name: "Rebuild voice track" }));
    expect(screen.getByRole("button", { name: "Rebuilding voice…" })).toBeDisabled();
    await waitFor(() => expect(calls(api, "POST", "/sources/s1/voice")).toHaveLength(1));
    expect(calls(api, "PUT", "/sources/s1/editor")).toHaveLength(1);
    expect(calls(api, "POST", "/sources/s1/voice")[0].body).toEqual({ expected_editor_revision: 5, segment_ids: [], acknowledge_possible_charge: false });
    await act(async () => pending.resolve({ job_id: "rebuild-job", segment_ids: [] }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeDisabled());
    endJob({ id: "rebuild-job", state: "completed" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeEnabled());
    studio.getState().dispose();
  });
  it("regenerates enabled translated segments when the engine changed instead of only assembling old audio", async () => {   // port inspector-components.test.tsx
    const { api, editor } = liveApi({ preview: "playable", editor: track({ engine_changed: true }) });
    const pending = api.defer("POST", "/sources/s1/voice");
    const { studio, user } = await renderPanel(api);
    expect(screen.getByText("Voice needs regenerating")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Regenerate voice" }));
    await waitFor(() => expect(calls(api, "POST", "/sources/s1/voice")).toHaveLength(1));
    const ids = editor().segments.filter((s) => s.voice_enabled && s.translated_text?.trim()).map((s) => s.id);
    expect(ids.length).toBeGreaterThan(0);
    expect(calls(api, "POST", "/sources/s1/voice")[0].body).toEqual({ expected_editor_revision: 4, segment_ids: ids, acknowledge_possible_charge: false });
    await act(async () => pending.resolve({ job_id: "regenerate-job", segment_ids: ids }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Regenerate voice" })).toBeDisabled());
    endJob({ id: "regenerate-job", state: "completed" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Regenerate voice" })).toBeEnabled());
    studio.getState().dispose();
  });
  it("shows the voice review error and refreshes audio when a job snapshot ends without an event", async () => {   // port voice-progress.test.tsx
    const { api } = liveApi({ preview: "playable" });
    api.on("POST", "/sources/s1/voice", { job_id: "j1", segment_ids: ["a", "b", "c"] });
    const { user } = renderStudio({ api, panel: "audio" });
    await user.click(await screen.findByRole("button", { name: "Generate voice" }));
    expect(await screen.findByRole("button", { name: "Generating voice…" })).toBeDisabled();
    const before = calls(api, "GET", "/sources/s1/editor").length;
    endJob({ id: "j1", state: "waiting_review", error_code: "TTS_LOCAL_FAILED" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Generate voice" })).toBeEnabled());
    expect(screen.getByRole("alert")).toHaveTextContent("The local voice model failed.");
    await waitFor(() => expect(calls(api, "GET", "/sources/s1/editor").length).toBeGreaterThan(before));
    // The stage actions are free again too: a voice job waiting for review has stopped.
    expect(screen.getByRole("button", { name: "Export full video" })).toBeEnabled();
  });
  it("shows an unknown voice error as the engine reports it", async () => {
    const job = fx.job({ id: "v1", kind: "tts", state: "failed", error_code: "NEW_ENGINE_CODE", error_detail: "speaker file is broken" });
    renderStudio({ api: studioApi({ preview: "playable", detail: { jobs: [job] } }), panel: "audio" });
    expect(await screen.findByText("speaker file is broken")).toBeVisible();
  });
  it("recovers the running voice job on editor remount and prevents a duplicate generation", async () => {   // port voice-progress.test.tsx
    const job = fx.job({ id: "existing-voice", kind: "tts", state: "running", step: "Generating voice · 12 / 67 segments" });
    const api = studioApi({ preview: "playable", detail: { jobs: [job], current_job: job } });
    renderStudio({ api, panel: "audio" });
    expect(await screen.findByRole("button", { name: "Generating voice…" })).toBeDisabled();
    expect(screen.getByRole("progressbar", { name: "Generating voice · 12 / 67 segments" })).toBeVisible();
    expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });
  it.each(["saving", "busy", "a video action starting", "AI running"] as const)("disables voice generation and rebuild while %s", async (blocker) => {
    const { studio } = await renderPanel(studioApi({ preview: "playable", editor: track({}) }));
    const buttons = ["Generate voice", "Rebuild voice track"].map((name) => screen.getByRole("button", { name }));
    for (const b of buttons) expect(b).toBeEnabled();
    block(studio, blocker);
    for (const b of buttons) expect(b).toBeDisabled();
    studio.getState().dispose();
  });
  it("does not generate voice over an unsaved engine, which the voice action would not save", async () => {
    const { studio } = await renderPanel(studioApi({ preview: "playable", editor: { ...track({}), localization_settings: localization({ provider: "f5" }) } }));
    await act(async () => { await studio.getState().setEngine("vieneu"); });
    expect(screen.getByRole("button", { name: "Generate voice" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeDisabled();
    expect(screen.getByText("Save your changes before generating voice.")).toBeVisible();
    studio.getState().dispose();
  });
  it("waits for a translated subtitle with voice on before generating", async () => {
    const segments = fixtureEditorState().segments.map((s) => ({ ...s, translated_text: null }));
    const { studio } = await renderPanel(studioApi({ preview: "playable", editor: { segments } }));
    expect(screen.getByRole("button", { name: "Generate voice" })).toBeDisabled();
    expect(screen.getByText("Enable voice for at least one translated subtitle before generating voice.")).toBeVisible();
    studio.getState().dispose();
  });
});
