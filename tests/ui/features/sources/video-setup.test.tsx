import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { VideoSetupPage } from "@/features/sources/VideoSetupPage";
import {
  SUBTITLE_BOX_ID, applyBoxes, fontSizeForBox, applyPreset, boxesFromSpec, linkSubtitleMask, presetFromDraft, sameDraft, setupErrors,
  type SetupDraft,
} from "@/features/sources/video-setup-model";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import type { SetupPut, SourceStartRequest } from "@/lib/api/types";
import { stubRect } from "../../setup";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState } from "../editor/fixtures";

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.12 };
let n = 0;
const ids = () => `id-${++n}`;
const baseSpec = () => structuredClone(DEFAULT_RENDER_SPEC);
const draftWith = (o: Partial<SetupDraft> = {}): SetupDraft => ({
  render_spec: baseSpec(), localization_settings: fixtureEditorState().localization_settings ?? null, extraction_mode: "ocr", ...o,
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
  it("derives a font size from the box height", () => {
    expect(fontSizeForBox(130)).toBe(52);
    expect(fontSizeForBox(10)).toBe(16);
    expect(fontSizeForBox(1000)).toBe(120);
  });
  it("saves a preset with its boxes and no project-only references", () => {
    const draft = draftWith({ render_spec: linkSubtitleMask({ ...baseSpec(), subtitle_box: BOX }, ids) });
    const value = presetFromDraft("Channel A", draft, fx.sourceDetail());
    expect(value.extraction_defaults).toMatchObject({ mode: "ocr", region: BOX });
    expect(value.render_spec_defaults?.subtitle_box).toEqual(BOX);
    expect(value.voice).toMatchObject({ reference_artifact_id: null, reference_asset_id: null });
  });
});

function Harness({ onChange = vi.fn(), onSave = vi.fn(), onStart = vi.fn(), busy = false, dirty = false, canStart = true, conflict = null as string | null } = {}) {
  const [draft, setDraft] = useState(() => draftWith({ render_spec: linkSubtitleMask({ ...baseSpec(), subtitle_box: BOX }, ids) }));
  return <VideoSetupPage title="Clip one" frame={{ src: null, kind: "image", width: 1920, height: 1080 }} draft={draft}
    onChange={(next) => { setDraft(next); onChange(next); }} onSave={onSave} onStart={onStart} busy={busy} dirty={dirty} canStart={canStart}
    conflict={conflict ? <div role="alert">{conflict}</div> : null}
    voicePanel={<p>Reference voice picker</p>} presetMenu={<button type="button">Preset picker</button>} />;
}

describe("Video setup page", () => {
  it("keeps watermark creation and editing inside its own compact section", async () => {
    render(<Harness />);
    const boxes = screen.getByRole("region", { name: "Boxes" });
    const watermarks = screen.getByRole("region", { name: "Watermarks" });
    expect(within(boxes).queryByRole("button", { name: "Draw watermark" })).toBeNull();
    await userEvent.setup().click(within(watermarks).getByRole("button", { name: "Draw watermark" }));
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(surface, { clientX: 50 + 300*i, clientY: 25, pointerId: 1, button: 0 });
      fireEvent.pointerMove(surface, { clientX: 250 + 300*i, clientY: 100, pointerId: 1 });
      fireEvent.pointerUp(surface, { clientX: 250 + 300*i, clientY: 100, pointerId: 1 });
    }
    expect(within(watermarks).getAllByRole("button", { name: /^Remove watermark/ })).toHaveLength(2);
    expect(screen.getAllByLabelText("Watermark text")).toHaveLength(1);
    expect(within(boxes).queryByText(/^Watermark:/)).toBeNull();
  });
  it("shows the stage, the sample line in the subtitle box and the panels; unsaved Start stays disabled", () => {
    render(<Harness dirty />);
    expect(screen.getByRole("heading", { name: "Clip one" })).toBeInTheDocument();
    expect(screen.getByText("Phụ đề tiếng Việt mẫu…")).toBeInTheDocument();
    expect(screen.getByLabelText("Original subtitles")).toHaveValue("blur");
    expect(screen.getByRole("region", { name: "Voice" })).toHaveTextContent("Reference voice picker");
    expect(screen.getByRole("button", { name: "Preset picker" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Advanced extraction" })).toBeNull();
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    expect(screen.getByText(/save setup before starting/)).toBeInTheDocument();
  });
  it("draws a logo box that becomes a mask and keeps the subtitle box", async () => {
    const change = vi.fn();
    render(<Harness onChange={change} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Draw logo box" }));
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    fireEvent.pointerDown(surface, { clientX: 50, clientY: 25, pointerId: 1, button: 0 });
    fireEvent.pointerMove(surface, { clientX: 250, clientY: 100, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 250, clientY: 100, pointerId: 1 });
    const spec = (change.mock.lastCall![0] as SetupDraft).render_spec;
    expect(spec.subtitle_box).toEqual(BOX);
    expect(spec.masks).toHaveLength(2);
    expect(spec.masks).toEqual(expect.arrayContaining([expect.objectContaining({ mode: "blur", rect: { x: 0.05, y: 0.05, width: 0.2, height: 0.15 } })]));
  });
  it("redrawing the subtitle box replaces it and moves its blur mask", () => {
    const change = vi.fn();
    render(<Harness onChange={change} />);
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    fireEvent.pointerDown(surface, { clientX: 100, clientY: 25, pointerId: 1, button: 0 });
    fireEvent.pointerMove(surface, { clientX: 900, clientY: 75, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 900, clientY: 75, pointerId: 1 });
    const spec = (change.mock.lastCall![0] as SetupDraft).render_spec;
    expect(spec.subtitle_box).toEqual({ x: 0.1, y: 0.05, width: 0.8, height: 0.1 });
    expect(spec.masks).toEqual([expect.objectContaining({ id: spec.subtitle_box_mask_id, rect: spec.subtitle_box })]);
  });
  it("blocks save/start while busy or conflicted", async () => {
    const save = vi.fn(), start = vi.fn();
    const view = render(<Harness onSave={save} onStart={start} dirty />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save setup" }));
    expect(save).toHaveBeenCalledTimes(1);
    view.rerender(<Harness onSave={save} onStart={start} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Start" }));
    expect(start).toHaveBeenCalledTimes(1);
    view.rerender(<Harness onSave={save} onStart={start} conflict="Changed elsewhere" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Changed elsewhere");
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    view.rerender(<Harness busy dirty />);
    expect(screen.getByRole("button", { name: "Save setup" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Draw watermark" })).toBeDisabled();
  });
});

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });
const ROUTE = "/projects/p1/sources/s1/setup";
function routeApi(setupStatus: "needs_setup" | "ready_to_start" = "needs_setup", subtitleBox: typeof BOX | null = null): MockApi {
  const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
    render_spec: { ...baseSpec(), subtitle_box: subtitleBox } });
  return createMockApi()
    .on("GET", "/projects/p1", fx.project())
    .on("GET", "/sources/s1", fx.sourceDetail({ setup_status: setupStatus, extraction_config: null }))
    .on("GET", "/sources/s1/editor", editor);
}

describe("video setup route", () => {
  it("saves other settings while an untranscribed reference clip waits, then imports its SRT transcript", async () => {
    let editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
      render_spec: { ...baseSpec(), subtitle_box: BOX } });
    const api = routeApi("ready_to_start", BOX)
      .on("GET", "/sources/s1/editor", () => editor)
      .on("PUT", "/sources/s1/setup", (b: unknown) => {
        const body = b as SetupPut;
        editor = { ...editor, editor_revision: editor.editor_revision + 1, render_spec: body.render_spec,
          localization_settings: body.localization_settings ?? null };
        return { editor_revision: editor.editor_revision, extraction_config_revision: 1,
          render_spec_revision: editor.editor_revision, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
      })
      .on("POST", "/sources/s1/voice-reference", (b: unknown) => {
        expect((b as FormData).get("transcript")).toBe("Xin chào các bạn");
        editor = { ...editor, localization_settings: { ...editor.localization_settings!, voice: {
          ...editor.localization_settings!.voice, reference_artifact_id: "voice-ref", reference_text: "Xin chào các bạn" } } };
        return { editor_revision: editor.editor_revision + 1, localization_settings: editor.localization_settings };
      });
    const app = renderApp({ route: ROUTE, api });
    await app.user.upload(await screen.findByLabelText("Reference clip (3–15 s)"), new File(["voice"], "voice.wav", { type: "audio/wav" }));
    fireEvent.change(screen.getByLabelText("Subtitle size (px)"), { target: { value: "72" } });
    await app.user.click(screen.getByRole("button", { name: "Save setup" }));
    await screen.findByText(/Setup saved. The reference clip is kept/);
    expect(api.calls.some((c) => c.path.endsWith("/voice-reference"))).toBe(false);
    expect(screen.getByLabelText("Subtitle size (px)")).toHaveValue(72);
    expect(screen.getByRole("button", { name: "Start pipeline" })).toBeDisabled();
    const transcript = new File(["srt"], "voice.srt", { type: "text/plain" });
    Object.defineProperty(transcript, "text", { value: async () => "1\n00:00:00,000 --> 00:00:02,000\nXin chào các bạn" });
    await app.user.upload(screen.getByLabelText("Reference transcript file"), transcript);
    await waitFor(() => expect(screen.getByLabelText("What the clip says")).toHaveValue("Xin chào các bạn"));
    await app.user.click(screen.getByRole("button", { name: "Save setup" }));
    expect(await screen.findByLabelText("Play reference voice")).toBeVisible();
  });
  it("requires a saved reference voice before starting local F5", async () => {
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", active_extraction_id: null,
      render_spec: { ...baseSpec(), subtitle_box: BOX } });
    editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, provider: "f5", reference_artifact_id: null } };
    const api = routeApi("ready_to_start", BOX).on("GET", "/sources/s1/editor", editor);
    renderApp({ route: ROUTE, api });
    expect(await screen.findByRole("button", { name: "Start pipeline" })).toBeDisabled();
    expect(screen.getByText(/Add and save a reference voice/)).toBeVisible();
    expect(api.calls.some((c) => c.path.endsWith("/start"))).toBe(false);
  });
  it("saves a selected reference clip together with setup and restores it after reopening", async () => {
    let editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
      render_spec: { ...baseSpec(), subtitle_box: BOX } });
    const api = routeApi("ready_to_start", BOX)
      .on("GET", "/settings/providers", { providers: [fx.providerView({ provider_id: "tts", role: "tts", adapter: "fake_tts", capabilities: { voices: [{ voice_id: "vi-1", label: "Voice one", gender: "female" }, { voice_id: "vi-2", label: "Voice two", gender: "male" }] } })] })
      .on("GET", "/sources/s1/editor", () => editor)
      .on("PUT", "/sources/s1/setup", (b: unknown) => {
        const body = b as SetupPut;
        editor = { ...editor, editor_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
        return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5,
          render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
      })
      .on("POST", "/sources/s1/voice-reference", (body: unknown) => {
        const form = body as FormData;
        expect(form.get("expected_editor_revision")).toBe("5");
        expect(form.get("transcript")).toBe("Xin chào các bạn");
        expect(form.get("file")).toBeInstanceOf(File);
        editor = { ...editor, editor_revision: 6, localization_settings: { ...editor.localization_settings!,
          voice: { ...editor.localization_settings!.voice, reference_artifact_id: "voice-ref", reference_text: "Xin chào các bạn", reference_sha256: "a".repeat(64) } } };
        return { editor_revision: 6, localization_settings: editor.localization_settings };
      });
    const app = renderApp({ route: ROUTE, api });
    const input = await screen.findByLabelText("Reference clip (3–15 s)");
    await app.user.upload(input, new File(["voice"], "voice.wav", { type: "audio/wav" }));
    await app.user.type(screen.getByLabelText("What the clip says"), "Xin chào các bạn");
    fireEvent.change(screen.getByLabelText("Subtitle size (px)"), { target: { value: "72" } });
    await app.user.selectOptions(screen.getByLabelText("Voice", { selector: "select" }), "vi-2");
    await app.user.click(screen.getByLabelText("Mirror the video"));
    await app.user.click(screen.getByRole("button", { name: "Save setup" }));
    await waitFor(() => expect(api.calls.filter((c) => c.path.endsWith("/voice-reference"))).toHaveLength(1));
    expect(await screen.findByLabelText("Play reference voice")).toBeVisible();
    app.unmount();
    renderApp({ route: ROUTE, api });
    expect(await screen.findByLabelText("Play reference voice")).toBeVisible();
    expect(screen.getByText("“Xin chào các bạn”")).toBeVisible();
    expect(screen.getByLabelText("Subtitle size (px)")).toHaveValue(72);
    expect(screen.getByLabelText("Voice", { selector: "select" })).toHaveValue("vi-2");
    expect(screen.getByLabelText("Mirror the video")).toBeChecked();
  });
  it("overrides the voice engine per video and saves it with Save setup", async () => {
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
      render_spec: { ...baseSpec(), subtitle_box: BOX } });
    editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, provider: "vizip" } };
    const api = routeApi("ready_to_start", BOX)
      .on("GET", "/sources/s1", fx.sourceDetail({ setup_status: "ready_to_start", extraction_config: null, voice_engine: null, effective_voice_engine: "vizip" }))
      .on("GET", "/sources/s1/editor", editor)
      .on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: null, max_turns: 40, max_repairs: 5, voice_engine: "vizip" })
      .on("GET", "/voice-engines", { engines: [
        { engine: "vizip", status: "ready", detail: null }, { engine: "f5", status: "ready", detail: null },
        { engine: "vieneu", status: "not_installed", detail: "Chưa cài VieNeu-TTS" }] })
      .on("PUT", "/sources/s1/setup", (b: unknown) => {
        const body = b as SetupPut;
        return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
      })
      .on("PUT", "/sources/s1/voice-engine", { voice_engine: "vieneu", effective_voice_engine: "vieneu" });
    const app = renderApp({ route: ROUTE, api });
    const select = await screen.findByLabelText("Voice engine");
    expect(screen.queryByLabelText("Voice provider")).not.toBeInTheDocument();
    expect(select).toHaveValue("");
    expect(screen.getByRole("option", { name: "Follow Settings (ViZipVoice)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save setup" })).toBeDisabled();
    await app.user.selectOptions(select, "VieNeu-TTS");
    expect(await screen.findByText("Not installed")).toBeVisible();
    expect(screen.getByRole("link", { name: "Open Models" })).toHaveAttribute("href", "/settings?section=models");
    expect(api.calls.some((c) => c.path === "/sources/s1/voice-engine")).toBe(false);
    await app.user.click(screen.getByRole("button", { name: "Save setup" }));
    await screen.findAllByText("Setup saved.");
    const puts = api.calls.filter((c) => c.method === "PUT" && c.path === "/sources/s1/voice-engine");
    expect(puts).toHaveLength(1);
    expect(puts[0].body).toEqual({ voice_engine: "vieneu" });
  });
  it("does not send the engine when it was not changed", async () => {
    const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null,
      render_spec: { ...baseSpec(), subtitle_box: BOX } });
    editor.localization_settings = { ...editor.localization_settings!, voice: { ...editor.localization_settings!.voice, provider: "f5" } };
    const api = routeApi("ready_to_start", BOX).on("GET", "/sources/s1/editor", editor)
      .on("PUT", "/sources/s1/setup", (b: unknown) => {
        const body = b as SetupPut;
        return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
      });
    const app = renderApp({ route: ROUTE, api });
    await screen.findByLabelText("Voice engine");
    fireEvent.change(screen.getByLabelText("Subtitle size (px)"), { target: { value: "72" } });
    await app.user.click(screen.getByRole("button", { name: "Save setup" }));
    await screen.findAllByText("Setup saved.");
    expect(api.calls.some((c) => c.path === "/sources/s1/voice-engine")).toBe(false);
  });
  it("saves the drawn box with the expected revisions in one request", async () => {
    const api = routeApi().on("PUT", "/sources/s1/setup", (b: unknown) => {
      const body = b as SetupPut;
      return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings ?? null };
    });
    renderApp({ route: ROUTE, api });
    const surface = await screen.findByTestId("region-surface");
    expect(screen.getByRole("button", { name: "Save setup" })).toBeDisabled(); // nothing to save yet
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    fireEvent.pointerDown(surface, { clientX: 100, clientY: 400, pointerId: 1, button: 0 });
    fireEvent.pointerMove(surface, { clientX: 900, clientY: 460, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 900, clientY: 460, pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Save setup" }));
    await waitFor(() => expect(api.calls.some((c) => c.method === "PUT")).toBe(true));
    const body = api.calls.find((c) => c.method === "PUT")!.body as SetupPut;
    expect(body).toMatchObject({ expected_editor_revision: 4, expected_active_extraction_id: null, expected_extraction_config_revision: null, extraction_mode: "ocr" });
    expect(body.render_spec.subtitle_box).toEqual({ x: 0.1, y: 0.8, width: 0.8, height: 0.12 });
    expect(body.render_spec.subtitle_style?.font_size_px).toBe(52); // follows the first box drawn
    expect(body.render_spec.masks).toEqual([expect.objectContaining({ id: body.render_spec.subtitle_box_mask_id, mode: "blur" })]);
  });
  it("starts the saved setup and reports a revision conflict without losing the page", async () => {
    const api = routeApi("ready_to_start", BOX).on("POST", "/sources/s1/start", { started: true, job_ids: ["j1", "j2"] });
    renderApp({ route: ROUTE, api });
    const start = await screen.findByRole("button", { name: "Start pipeline" });
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);
    fireEvent.click(screen.getByRole("radio", { name: /Continue automatically/ }));
    fireEvent.click(screen.getByRole("button", { name: "Start processing" }));
    await screen.findByText(/Started: extract/);
    const body = api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/start")!.body as SourceStartRequest;
    expect(body).toEqual({ expected_editor_revision: 4, expected_extraction_config_revision: null, until: "preview_rendered" });

    api.fail("POST", "/sources/s1/start", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 6 } });
    fireEvent.click(screen.getByRole("button", { name: "Start pipeline" }));
    fireEvent.click(screen.getByRole("radio", { name: /Continue automatically/ }));
    fireEvent.click(screen.getByRole("button", { name: "Start processing" }));
    expect(await screen.findByText(/changed elsewhere/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Reload" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Start pipeline" })).toBeDisabled();
  });
});
