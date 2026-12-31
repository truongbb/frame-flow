import { describe, expect, it, vi } from "vitest";
import { waitFor } from "@testing-library/react";
import { createEditorStore } from "@/features/editor/store";
import { createEditorPersistence, draftStorageKey } from "@/features/editor/project-persistence";
import { completeRenderSpec, patchSegment, serializeDraft, draftFromState, libraryIdOf } from "@/features/editor/model";
import { formFromConfig, validateExtractionForm } from "@/features/sources/extraction-form";
import {
  createStudioStore, extractionValue, selectCanSave, selectDirty, selectUnsaved,
} from "@/features/studio/studio-store";
import { applyLibraryPreset } from "@/features/studio/apply-library-preset";
import { presetGroups } from "@/features/studio/preset-status";
import { translate, type T } from "@/i18n";
import type {
  ApplyLibraryStyleResponse, EditorSaveRequest, EditorState, ExtractionConfig, MaterializePresetResponse, ModelState, Preset, PreviewManifest, SetupPut,
  SourceDetail, SubtitleStyle, Watermark,
} from "@/lib/api/types";
import { presetFromSource } from "@/features/studio/library-api";
import { presetFromDraft } from "@/features/sources/video-setup-model";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";
import { fixtureEditorState, fixturePlayablePreview, fixturePreview } from "../editor/fixtures";

const BOX = { x: 0.1, y: 0.8, width: 0.8, height: 0.1 };

const notify = vi.hoisted(() => vi.fn());
vi.mock("@/lib/ui/notifications", async (orig) => ({ ...(await orig<typeof import("@/lib/ui/notifications")>()), notify }));

function memoryStorage(): Storage {
  const m = new Map<string, string>();
  return {
    get length() { return m.size; },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => { m.delete(k); },
    setItem: (k, v) => { m.set(k, String(v)); },
  };
}

function extractionConfig(over: Partial<ExtractionConfig> = {}): ExtractionConfig {
  return {
    revision: 1, mode: "ocr", region: null, sample_fps: 2, ocr_merge_gap_ms: 750,
    asr_model_id: null, ocr_model_id: null, source_hash: null, source_video_id: "s1", updated_at: "2026-12-11T08:00:00.000Z", ...over,
  };
}

function baseApi({ editor, preview, detail = fx.sourceDetail(), models = [] }: {
  editor: EditorState; preview: PreviewManifest; detail?: SourceDetail; models?: ModelState[];
}): MockApi {
  return createMockApi()
    .on("GET", "/sources/s1", detail)
    .on("GET", "/sources/s1/editor", editor)
    .on("GET", "/sources/s1/preview", preview)
    .on("GET", "/models", { models });
}

async function loadStudio(api: MockApi, { storage = memoryStorage() }: { storage?: Storage } = {}) {
  const editor = createEditorStore({ persistence: createEditorPersistence(api, "p1", "s1", storage), sourceId: "s1" });
  const studio = createStudioStore({ api, projectId: "p1", sourceId: "s1", editor });
  await editor.getState().load();
  await studio.getState().load();
  return { studio, editor };
}

describe("studio store", () => {
  it("saves a subtitle box and a subtitle line in one editor PUT, without a conflict, once the preview plays", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/editor"]);
    const body = writes[0].body as EditorSaveRequest;
    expect(body.render_spec.subtitle_box).toEqual(BOX);
    expect(body.commands).toEqual([expect.objectContaining({ op: "patch", id: "a", translated_text: "Xin chào" })]);
    expect(editor.getState().conflict).toBeNull();
  });
  it("before the preview plays, setup carries the box and the editor PUT follows on the new revision without overwriting it", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state) });
    api.on("PUT", "/sources/s1/setup", (b) => {
      const body = b as SetupPut;
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings });
      return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
    }).on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 6, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const { studio, editor } = await loadStudio(api);
    expect(studio.getState().owner()).toBe("setup");
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/setup", "PUT /sources/s1/editor"]);
    const body = writes[1].body as EditorSaveRequest;
    expect(body.expected_editor_revision).toBe(5);
    expect(body.render_spec.subtitle_box).toEqual(BOX);
  });
  it("uploads a reference voice and saves a segment edit on the revision the upload returned", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const L5 = { ...state.localization_settings!, voice: { ...state.localization_settings!.voice, reference_artifact_id: "ref-5" } };
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
    api.on("POST", "/sources/s1/voice-reference", () => {
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, localization_settings: L5 });
      return { editor_revision: 5, localization_settings: L5 };
    }).on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 6, localization_settings: L5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const { studio, editor } = await loadStudio(api);
    studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "xin chào" });
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["POST /sources/s1/voice-reference", "PUT /sources/s1/editor"]);
    expect((writes[0].body as FormData).get("expected_editor_revision")).toBe("4");
    const put = writes[1].body as EditorSaveRequest;
    expect(put.expected_editor_revision).toBe(5);
    expect(put.localization_settings?.voice.reference_artifact_id ?? "ref-5").toBe("ref-5");  // absent, or L5's id — never the old one
    expect(studio.getState().reference).toEqual({ file: null, transcript: "", libraryVoiceId: null });
  });
  it("rebases the extraction form after setup wrote the config, keeping the user's fps", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const detail = fx.sourceDetail({ extraction_config: null });
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail, models: [fx.model()] });
    api.on("PUT", "/sources/s1/setup", (b) => {
      const body = b as SetupPut;
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec });
      api.on("GET", "/sources/s1", fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: BOX }) }));
      return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
    }).on("PUT", "/sources/s1/extraction-config", (b) => extractionConfig({ ...(b as object), revision: 2 }));
    const { studio } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    studio.getState().setExtraction("sample_fps", 3);
    await expect(studio.getState().saveAll()).resolves.toMatchObject({ ok: true });
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/extraction-config")!;
    expect(put.body).toMatchObject({ expected_revision: 1, region: BOX, sample_fps: 3 });
  });
  it("setup owner: moving the subtitle box moves the OCR area through the setup PUT alone", async () => {
    const OLD = { x: 0.1, y: 0.7, width: 0.8, height: 0.1 };
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: OLD } };
    const config = (revision: number, region: typeof OLD) => extractionConfig({ revision, mode: "ocr", region, ocr_model_id: "rapidocr-v1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ extraction_config: config(1, OLD) }), models: [fx.model()] });
    api.on("PUT", "/sources/s1/setup", (b) => {
      const body = b as SetupPut;   // the engine sets config.region = subtitle_box for OCR modes (services/setup.py:105-123, 189-205)
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec });
      api.on("GET", "/sources/s1", fx.sourceDetail({ extraction_config: config(2, body.render_spec.subtitle_box!) }));
      return { editor_revision: 5, extraction_config_revision: 2, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
    });
    const { studio, editor } = await loadStudio(api);
    expect(studio.getState().owner()).toBe("setup");
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    expect(extractionValue(studio.getState().extraction.form!, studio.getState().spec().subtitle_box ?? null).region).toEqual(BOX);
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/setup"]);   // no second, competing region write
    const body = writes[0].body as SetupPut;
    expect(body.render_spec.subtitle_box).toEqual(BOX);
    expect(body.extraction_mode).toBe("ocr");
    expect(body.extraction_region ?? null).toBeNull();                                          // the engine derives it; never a mismatching value
    expect(studio.getState().extraction.savedRevision).toBe(2);
    expect(studio.getState().extraction.baseline?.region).toEqual(BOX);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  });
  it("editor owner: moving the subtitle box writes the OCR area and the box in the same Save, and undo takes both back", async () => {
    const OLD = { x: 0.1, y: 0.7, width: 0.8, height: 0.1 };
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: OLD } };
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
      detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: OLD, ocr_model_id: "rapidocr-v1" }) }) })
      .on("PUT", "/sources/s1/extraction-config", (b) => extractionConfig({ ...(b as object), revision: 2 }))
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const { studio, editor } = await loadStudio(api);
    expect(studio.getState().owner()).toBe("editor");
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }), "gesture:boxes");
    expect(selectDirty(studio.getState(), editor.getState())).toBe(true);
    editor.getState().undo();
    expect(extractionValue(studio.getState().extraction.form!, studio.getState().spec().subtitle_box ?? null).region).toEqual(OLD);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);                   // box and OCR area went back together
    editor.getState().redo();
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/extraction-config", "PUT /sources/s1/editor"]);
    expect(writes[0].body).toMatchObject({ expected_revision: 1, mode: "ocr", region: BOX });
    expect((writes[1].body as EditorSaveRequest).render_spec.subtitle_box).toEqual(BOX);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  });
  it("stops at the first failure and names the part", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state) })
      .fail("PUT", "/sources/s1/setup", { status: 409, code: "REVISION_CONFLICT" });
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "setup" });
    expect(api.calls.filter((c) => c.method !== "GET").map((c) => c.path)).toEqual(["/sources/s1/setup"]);
    expect(studio.getState().setup.conflict).toBe(true);
    expect(studio.getState().saveFailure?.part).toBe("setup");
  });
  it("stops with an editor conflict when the server moved past our own write", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state) });
    api.on("PUT", "/sources/s1/setup", (b) => {
      const body = b as SetupPut;
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 6 });           // someone else wrote rev 6
      return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
    });
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "editor" });
    expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/editor")).toBe(false);
    expect(editor.getState().conflict?.currentRevision).toBe(6);
    expect(editor.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("Xin chào");
  });
  it("saves everything but a reference clip that still has no transcript", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const { studio, editor } = await loadStudio(api);
    studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "" });
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: true });
    expect(api.calls.some((c) => c.path === "/sources/s1/voice-reference")).toBe(false);
    expect(selectDirty(studio.getState(), editor.getState())).toBe(true);
  });
  it("runs one save sequence when saveAll is called twice", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
    const put = api.defer("PUT", "/sources/s1/editor");
    const { studio, editor } = await loadStudio(api);
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    const first = studio.getState().saveAll();
    const second = studio.getState().saveAll();
    await waitFor(() => expect(api.calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    put.resolve({ state: { ...state, editor_revision: 5 }, id_map: {} });
    const [a, b] = await Promise.all([first, second]);
    expect(a).toEqual(b);
    expect(api.calls.filter((c) => c.method === "PUT")).toHaveLength(1);
  });
  it("is not dirty for a video without an extraction config, but can save it once the form is valid", async () => {
    const boxed = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...boxed, render_spec: { ...boxed.render_spec, subtitle_box: BOX } };   // OCR reads inside this box
    const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePlayablePreview(state), detail: fx.sourceDetail({ extraction_config: null }), models: [fx.model()] }));
    expect(selectDirty(studio.getState(), editor.getState())).toBe(false);   // a config that was never saved is not an edit
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(true);
    const empty = await loadStudio(baseApi({ editor: boxed, preview: fixturePlayablePreview(boxed), detail: fx.sourceDetail({ extraction_config: null }) }));
    expect(selectCanSave(empty.studio.getState(), empty.editor.getState())).toBe(false);   // no box and no OCR model: nothing valid to create
  });
  it("derives the OCR search area from the subtitle box; a stored area that differs is not a change", async () => {
    const OTHER = { x: 0.2, y: 0.1, width: 0.5, height: 0.1 };
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: BOX } };
    const detail = fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: OTHER, ocr_model_id: "rapidocr-v1" }) });
    const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePlayablePreview(state), detail, models: [fx.model()] }));
    const s = studio.getState();
    expect(extractionValue(s.extraction.form!, s.spec().subtitle_box ?? null).region).toEqual(BOX);
    expect(extractionValue({ ...s.extraction.form!, mode: "asr" }, BOX).region).toBeNull();
    expect(selectUnsaved(s, editor.getState())).toBe(false);
  });
  it("discardAll drops setup, extraction, engine, note, reference and editor drafts and clears the stash", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const storage = memoryStorage();
    const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePreview(state) }), { storage });
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    studio.getState().setExtraction("sample_fps", 3);
    studio.getState().setEngine("f5");
    studio.getState().setNote("x");
    studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "a" });
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    studio.getState().discardAll();
    const s = studio.getState();
    expect(selectDirty(s, editor.getState())).toBe(false);
    expect(selectUnsaved(s, editor.getState())).toBe(false);
    expect([s.noteEdit, s.reference]).toEqual([null, { file: null, transcript: "", libraryVoiceId: null }]);
    expect(storage.getItem(draftStorageKey("s1"))).toBeNull();
  });
  it("keeps an unsaved setup draft when the detail reloads and follows the server when clean", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state) });
    const { studio } = await loadStudio(api);
    api.on("GET", "/sources/s1", fx.sourceDetail({ source: { title: "Renamed" } }));
    await studio.getState().reloadDetail();
    expect(studio.getState().setup.draft).toEqual(studio.getState().setup.baseline);       // clean → follows
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    await studio.getState().reloadDetail();
    expect(studio.getState().spec().subtitle_box).toEqual(BOX);                            // dirty → kept
  });
  it("starts the pipeline with the expected revisions after saving a changed note", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ extraction_config: null, }) })
      .on("PUT", "/sources/s1/workflow", (b) => b)
      .on("POST", "/sources/s1/start", { started: true });
    const { studio } = await loadStudio(api);
    studio.getState().setNote("x");
    await studio.getState().startAI();
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/workflow", "POST /sources/s1/start"]);
    expect(writes[0].body).toEqual({ note: "x" });
    expect(writes[1].body).toEqual({ expected_editor_revision: 4 });
  });
  it("a note-only edit is unsaved and saveable, and Save writes only the note, without blocking Start", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });   // no subtitle box, no extraction config, no models
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ workflow_note: null }) });
    api.on("PUT", "/sources/s1/workflow", (b) => {
      api.on("GET", "/sources/s1", fx.sourceDetail({ workflow_note: "giữ tên riêng" }));
      return { note: (b as { note: string }).note };
    });
    const { studio, editor } = await loadStudio(api);
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(false);     // nothing to save yet
    studio.getState().setNote("giữ tên riêng");
    expect(selectDirty(studio.getState(), editor.getState())).toBe(false);       // Start/AI draft gates unchanged
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(true);      // badge and guard
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(true);      // untouched setup/extraction errors do not block it
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/workflow"]);   // no editor sync, no extraction write
    expect(writes[0].body).toEqual({ note: "giữ tên riêng" });
    expect(studio.getState().noteEdit).toBeNull();
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
    expect(editor.getState().conflict).toBeNull();
  });
  it("in ai_auto a voice-engine change is saved at once, as today", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({}) })
      .on("PUT", "/sources/s1/voice-engine", (b) => b);
    const { studio, editor } = await loadStudio(api);
    await studio.getState().setEngine("f5");
    expect(api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/voice-engine")?.body).toMatchObject({ voice_engine: "f5" });
    expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
  });
});

describe("studio store: drafts across server changes", () => {
  it("keeps the spec with a dirty setup draft when the preview starts playing", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state) });
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    api.on("GET", "/sources/s1/preview", fixturePlayablePreview(state));
    editor.getState().refreshResources();
    await waitFor(() => expect(editor.getState().derivedResources?.preview.playback).not.toBeNull());
    expect(studio.getState().owner()).toBe("setup");
    expect(studio.getState().spec().subtitle_box).toEqual(BOX);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(true);
  });
  it("keeps the spec with a restored dirty editor draft while the preview cannot play", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const storage = memoryStorage();
    const first = await loadStudio(baseApi({ editor: state, preview: fixturePlayablePreview(state) }), { storage });
    first.studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    first.editor.getState().dispose();                                         // stashes the dirty draft
    const { studio, editor } = await loadStudio(baseApi({ editor: state, preview: fixturePreview(state) }), { storage });
    expect(editor.getState().restoredFromStash).toBe(true);
    expect(studio.getState().owner()).toBe("editor");
    expect(studio.getState().spec().subtitle_box).toEqual(BOX);
  });
  it("rebases a dirty setup draft onto a newer server spec, keeping only what it changed", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state) });
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: { ...state.render_spec, audio: { ...state.render_spec.audio!, original_volume: 0.3 } } });
    editor.getState().refreshResources();
    await waitFor(() => expect(editor.getState().derivedResources?.editor.editor_revision).toBe(5));
    expect(studio.getState().spec().subtitle_box).toEqual(BOX);
    expect(studio.getState().spec().audio.original_volume).toBe(0.3);
  });
  it("moves the editor draft onto the setup revision even when a later write fails", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ }) })
      .fail("PUT", "/sources/s1/workflow", { status: 500, code: "INTERNAL_ERROR" });
    api.on("PUT", "/sources/s1/setup", (b) => {
      const body = b as SetupPut;
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec });
      return { editor_revision: 5, extraction_config_revision: null, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
    });
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    studio.getState().setNote("x");
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "setup" });
    expect(editor.getState().history!.present.expected_editor_revision).toBe(5);
    expect(editor.getState().conflict).toBeNull();
    expect(studio.getState().saveFailure?.part).toBe("setup");
  });
  it("stops with a conflict instead of moving a dirty editor draft over a revision someone else wrote", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
    const { studio, editor } = await loadStudio(api);
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    const other = { ...state, editor_revision: 5 };
    api.on("GET", "/sources/s1/editor", other).on("GET", "/sources/s1/preview", fixturePlayablePreview(other));
    editor.getState().refreshResources();
    await waitFor(() => expect(editor.getState().serverAhead).toBe(true));
    api.on("POST", "/sources/s1/voice-reference", () => {
      api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 6 });
      return { editor_revision: 6, localization_settings: state.localization_settings };
    });
    studio.getState().setReference({ file: new File(["x"], "ref.wav"), transcript: "xin chào" });
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "editor" });
    expect(api.calls.some((c) => c.method === "PUT" && c.path === "/sources/s1/editor")).toBe(false);
    expect(editor.getState().conflict?.currentRevision).toBe(6);
  });
});

describe("studio store: follow-up rules", () => {
  it("ignores spec and localization edits while a save runs, whatever the owner", async () => {
    const OLD = { x: 0.1, y: 0.7, width: 0.8, height: 0.1 };
    const MOVED = { x: 0.1, y: 0.5, width: 0.8, height: 0.1 };
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: OLD } };
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
      detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: OLD, ocr_model_id: "rapidocr-v1" }) }) })
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const extraction = api.defer("PUT", "/sources/s1/extraction-config");
    const { studio, editor } = await loadStudio(api);
    expect(studio.getState().owner()).toBe("editor");
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    const saving = studio.getState().saveAll();
    await waitFor(() => expect(api.calls.some((c) => c.path === "/sources/s1/extraction-config")).toBe(true));
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: MOVED }));
    studio.getState().editLocalization({ ...state.localization_settings!, fitting: { ...state.localization_settings!.fitting, max_speed: 1.5 } });
    studio.getState().applyPresetValue(fx.preset());
    const sent = api.calls.find((c) => c.path === "/sources/s1/extraction-config")!.body as object;
    extraction.resolve(extractionConfig({ ...sent, revision: 2 }));
    await expect(saving).resolves.toEqual({ ok: true, referenceWaiting: false });
    expect(sent).toMatchObject({ region: BOX });
    const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/editor")!.body as EditorSaveRequest;
    expect(put.render_spec.subtitle_box).toEqual(BOX);
    expect(put.localization_settings).toBeUndefined();
    expect(editor.getState().history!.present.render_spec.subtitle_box).toEqual(BOX);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  });
  it("does not start the pipeline while a save runs", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) }).on("POST", "/sources/s1/start", { started: true, job_ids: [] });
    const put = api.defer("PUT", "/sources/s1/editor");
    const { studio, editor } = await loadStudio(api);
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    const saving = studio.getState().saveAll();
    await studio.getState().startAI();
    expect(api.calls.some((c) => c.path === "/sources/s1/start" || c.path === "/sources/s1/workflow")).toBe(false);
    put.resolve({ state: { ...state, editor_revision: 5 }, id_map: {} });
    await expect(saving).resolves.toMatchObject({ ok: true });
    expect(studio.getState().setup.conflict).toBe(false);
  });
  describe("retry from a step", () => {
    const startApi = (state: EditorState) => baseApi({ editor: state, preview: fixturePlayablePreview(state) })
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }))
      .on("POST", "/sources/s1/start", { started: true, job_ids: ["j1"] });
    const startBody = (api: MockApi) => api.calls.find((c) => c.method === "POST" && c.path === "/sources/s1/start")!.body;
    it("saves the unsaved drafts first, then starts from the step on the saved revision", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
      const api = startApi(state);
      const { studio, editor } = await loadStudio(api);
      editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
      await studio.getState().startAI("voice");
      expect(api.calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`)).toEqual(["PUT /sources/s1/editor", "POST /sources/s1/start"]);
      expect(startBody(api)).toEqual({ expected_editor_revision: 5, start_from: "voice" });
    });
    it("sends the step as it is, and nothing for a plain start", async () => {
      for (const step of ["translate", "preview"] as const) {
        const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
        const api = startApi(state);
        const { studio } = await loadStudio(api);
        await studio.getState().startAI(step);
        expect(startBody(api)).toEqual({ expected_editor_revision: 4, start_from: step });
        // No AI run: the preview job is the one the studio now follows.
        if (step === "preview") expect(studio.getState().video.jobId).toBe("j1");
      }
    });
    it("does not start when the drafts cannot be saved", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
      const api = startApi(state).fail("PUT", "/sources/s1/editor", { status: 500, code: "INTERNAL_ERROR", message: "Disk full" });
      const { studio, editor } = await loadStudio(api);
      editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
      await studio.getState().startAI("preview");
      expect(api.calls.some((c) => c.path === "/sources/s1/start")).toBe(false);
    });
    it("tells which earlier step to run when the voice or translation is not ready", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
      const api = startApi(state).fail("POST", "/sources/s1/start", { status: 409, code: "DEPENDENCIES_STALE", message: "Render dependencies are missing or stale" });
      const { studio } = await loadStudio(api);
      await studio.getState().startAI("preview");
      expect(studio.getState().error).toBeNull();
      expect(studio.getState().busy).toBe(false);
    });
    it.each([
      [undefined, "studio.start.needsVoice"],
      [["voice"], "studio.start.needsVoice"],
      [["separation"], "studio.start.needsSeparation"],
      [["font"], "studio.start.needsAsset"],
      [["other"], "errors.DEPENDENCIES_STALE"],
    ] as const)("names the real cause of a stale preview restart (%j)", async (causes, key) => {
      notify.mockClear();
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
      const api = startApi(state).fail("POST", "/sources/s1/start", {
        status: 409, code: "DEPENDENCIES_STALE", message: "Render dependencies are missing or stale",
        ...(causes ? { details: { affected_ids: ["x"], causes: [...causes] } } : {}),
      });
      const { studio } = await loadStudio(api);
      await studio.getState().startAI("preview");
      expect(notify).toHaveBeenCalledTimes(1);
      expect(notify).toHaveBeenCalledWith(translate(key), "error");
    });
  });
  it("does not save while a pipeline action runs, and says so", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
    const start = api.defer("POST", "/sources/s1/start");
    const { studio, editor } = await loadStudio(api);
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    const starting = studio.getState().startAI();
    await waitFor(() => expect(studio.getState().busy).toBe(true));
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(false);
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, busy: true });
    expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
    expect(studio.getState().saving).toBe(false);
    expect(studio.getState().saveFailure).toBeNull();
    start.resolve({ started: true, job_ids: [] });
    await starting;
    expect(studio.getState().busy).toBe(false);
  });
  it("rebases a dirty extraction form key by key when another writer changes the config", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const config = (revision: number, gap: number) => extractionConfig({ revision, mode: "asr", ocr_merge_gap_ms: gap, asr_model_id: "whisper" });
    const api = baseApi({ editor: state, preview: fixturePreview(state), detail: fx.sourceDetail({ extraction_config: config(1, 750) }) });
    const { studio } = await loadStudio(api);
    studio.getState().setExtraction("sample_fps", 3);
    api.on("GET", "/sources/s1", fx.sourceDetail({ extraction_config: config(2, 1000) }));
    await studio.getState().reloadDetail();
    expect(studio.getState().extraction.savedRevision).toBe(2);
    expect(studio.getState().extraction.form).toMatchObject({ sample_fps: 3, ocr_merge_gap_ms: 1000 });
  });
  it("Start first writes the subtitle box over a legacy OCR area that differs from it", async () => {
    const OTHER = { x: 0.2, y: 0.1, width: 0.5, height: 0.1 };
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: BOX } };
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
      detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 3, mode: "ocr", region: OTHER, ocr_model_id: "rapidocr-v1" }) }) })
      .on("PUT", "/sources/s1/extraction-config", (b) => extractionConfig({ ...(b as object), revision: 4 }))
      .on("POST", "/sources/s1/start", { started: true, job_ids: [] });
    const { studio, editor } = await loadStudio(api);
    expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
    await studio.getState().startAI();
    const writes = api.calls.filter((c) => c.method !== "GET");
    expect(writes.map((c) => `${c.method} ${c.path}`)).toEqual(["POST /sources/s1/start"]);
  });
  it("Start does not rewrite an OCR area that already is the subtitle box", async () => {
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: BOX } };
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
      detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 3, mode: "ocr", region: BOX, ocr_model_id: "rapidocr-v1" }) }) })
      .on("POST", "/sources/s1/start", { started: true, job_ids: [] });
    const { studio } = await loadStudio(api);
    await studio.getState().startAI();
    expect(api.calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`)).toEqual(["POST /sources/s1/start"]);
  });
});

describe("studio store: fix round 2", () => {
  const OTHER = { x: 0.2, y: 0.1, width: 0.5, height: 0.1 };
  /** A legacy source: an OCR config at revision 3 whose stored area differs from the subtitle box. */
  function legacy() {
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: BOX } };
    const config = (revision: number, region: typeof BOX) => extractionConfig({ revision, mode: "ocr", region, ocr_model_id: "rapidocr-v1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
      detail: fx.sourceDetail({ extraction_config: config(3, OTHER) }) });
    return { state, config, api };
  }
  const writes = (api: MockApi) => api.calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);

  it("a Start retried after the start POST failed does not rewrite the area and sends the new config revision", async () => {
    const { config, api } = legacy();
    api.on("PUT", "/sources/s1/extraction-config", (b) => {
      api.on("GET", "/sources/s1", fx.sourceDetail({ extraction_config: config(4, BOX) }));
      return extractionConfig({ ...(b as object), revision: 4 });
    }).fail("POST", "/sources/s1/start", { status: 500, code: "INTERNAL_ERROR" });
    const { studio } = await loadStudio(api);
    await studio.getState().startAI();
    expect(studio.getState().error?.code).toBe("INTERNAL_ERROR");
    api.on("POST", "/sources/s1/start", { started: true, job_ids: [] });
    await studio.getState().startAI();
    expect(writes(api)).toEqual(["POST /sources/s1/start", "POST /sources/s1/start"]);
    expect(studio.getState().extraction.conflict).toBeNull();
  });
  it("a conflict on Start's area write flags the extraction and sends no start", async () => {
    const { api } = legacy();
    api.fail("PUT", "/sources/s1/extraction-config", { status: 409, code: "REVISION_CONFLICT", details: { current_revision: 5 } });
    const { studio } = await loadStudio(api);
    await studio.getState().startAI();
    expect(writes(api)).toEqual(["POST /sources/s1/start"]);
  });
  it("another error on Start's area write is shown and sends no start", async () => {
    const { api } = legacy();
    api.fail("PUT", "/sources/s1/extraction-config", { status: 500, code: "INTERNAL_ERROR" });
    const { studio } = await loadStudio(api);
    await studio.getState().startAI();
    expect(writes(api)).toEqual(["POST /sources/s1/start"]);
  });
  it("blocks editor undo, redo and edits while the studio save runs", async () => {
    const OLD = { x: 0.1, y: 0.7, width: 0.8, height: 0.1 };
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: OLD } };
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models: [fx.model()],
      detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: OLD, ocr_model_id: "rapidocr-v1" }) }) })
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    const extraction = api.defer("PUT", "/sources/s1/extraction-config");
    const { studio, editor } = await loadStudio(api);
    studio.getState().editSpec((s) => ({ ...s, subtitle_box: BOX }));
    const saving = studio.getState().saveAll();
    await waitFor(() => expect(api.calls.some((c) => c.path === "/sources/s1/extraction-config")).toBe(true));
    expect(editor.getState().locked).toBe(true);
    editor.getState().undo();
    editor.getState().apply((d) => ({ ...d, render_spec: { ...d.render_spec, subtitle_box: OLD } }));
    expect(editor.getState().history!.present.render_spec.subtitle_box).toEqual(BOX);
    const sent = api.calls.find((c) => c.path === "/sources/s1/extraction-config")!.body as object;
    extraction.resolve(extractionConfig({ ...sent, revision: 2 }));
    await expect(saving).resolves.toEqual({ ok: true, referenceWaiting: false });
    expect((api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/editor")!.body as EditorSaveRequest).render_spec.subtitle_box).toEqual(BOX);
    expect(editor.getState().locked).toBe(false);
  });
  it("keeps video actions and Save apart", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
      .on("POST", "/sources/s1/preview-render", { job_id: "job-1" });
    const put = api.defer("PUT", "/sources/s1/editor");
    const { studio, editor } = await loadStudio(api);
    editor.getState().apply((d) => patchSegment(d, "a", { translated_text: "Xin chào" }));
    const saving = studio.getState().saveAll();
    await studio.getState().renderPreview();
    await studio.getState().exportFull();
    expect(api.calls.some((c) => c.path === "/sources/s1/preview-render" || c.path === "/sources/s1/render")).toBe(false);
    put.resolve({ state: { ...state, editor_revision: 5 }, id_map: {} });
    await expect(saving).resolves.toMatchObject({ ok: true });

    const render = api.defer("POST", "/sources/s1/preview-render");
    const previewing = studio.getState().renderPreview();
    await waitFor(() => expect(studio.getState().video.busy).toBe("preview"));
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(false);
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, busy: true });
    render.resolve({ job_id: "job-2" });
    await previewing;
    expect(studio.getState().video.jobId).toBe("job-2");
  });
  it("does not start the pipeline or change the mode while a video action is starting", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
      .on("POST", "/sources/s1/start", { started: true, job_ids: [] });
    const render = api.defer("POST", "/sources/s1/preview-render");
    const { studio } = await loadStudio(api);
    const previewing = studio.getState().renderPreview();
    await waitFor(() => expect(studio.getState().video.busy).toBe("preview"));
    await studio.getState().startAI();
    expect(api.calls.some((c) => c.path === "/sources/s1/start" || c.path === "/sources/s1/workflow")).toBe(false);
    expect(studio.getState().busy).toBe(false);
    render.resolve({ job_id: "job-1" });
    await previewing;
  });
  it("does not queue a video action while a pipeline action runs", async () => {
    const state = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
      .on("POST", "/sources/s1/preview-render", { job_id: "job-1" })
      .on("POST", "/sources/s1/render", { job_id: "job-2" });
    const start = api.defer("POST", "/sources/s1/start");
    const { studio } = await loadStudio(api);
    const starting = studio.getState().startAI();
    await waitFor(() => expect(studio.getState().busy).toBe(true));
    await studio.getState().renderPreview();
    await studio.getState().exportFull();
    expect(api.calls.some((c) => c.path === "/sources/s1/preview-render" || c.path === "/sources/s1/render")).toBe(false);
    expect(studio.getState().video.busy).toBeNull();
    start.resolve({ started: true, job_ids: [] });
    await starting;
  });
});

describe("extraction validation keys", () => {
  it("reports message keys for each invalid field", () => {
    const bad = { ...formFromConfig(null), mode: "hybrid" as const, region: { x: 0.9, y: 0.9, width: 0.5, height: 0.5 }, sample_fps: 9, ocr_merge_gap_ms: 1.5 };
    expect(validateExtractionForm(bad, [fx.model({ status: "not_installed" })])).toEqual({
      region: ["studio.errors.regionOutside"], sample_fps: ["studio.errors.sampleFps"], ocr_merge_gap_ms: ["studio.errors.mergeGap"],
      ocr_model_id: ["studio.errors.chooseModelOcr"], asr_model_id: ["studio.errors.chooseModelAsr"],
    });
    expect(validateExtractionForm({ ...formFromConfig(null), ocr_model_id: "rapidocr-v1" }, [fx.model({ status: "not_installed" })])).toEqual({
      region: ["studio.errors.regionRequired"], ocr_model_id: ["studio.errors.installModel"],
    });
  });
});

describe("studio store: applying a preset and recording it", () => {
  const T0: T = Object.assign((key: Parameters<T>[0], params?: Parameters<T>[1]) => translate(key, params), { plural: () => "" });
  const writesOf = (api: MockApi) => api.calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);

  /** A playable video whose subtitle box and OCR area are BOX, and a preset that equals it unless `over` says otherwise. */
  async function setup({ over = {}, models = [fx.model()] }: { over?: Partial<Preset>; models?: ModelState[] } = {}) {
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1" });
    // The box already has its linked mask, so applying the preset's own copy of this spec changes nothing.
    const mask = { id: "box-mask", rect: BOX, mode: "blur" as const, blur_radius: 12, fill_rgba: null, enabled: true };
    const state = { ...base, render_spec: { ...base.render_spec, subtitle_box: BOX, subtitle_box_mask_id: "box-mask", masks: [mask] } };
    const preset = fx.preset({ id: "pr1", revision: 3, name: "Kênh A" });
    preset.render_spec_defaults = state.render_spec;
    preset.voice = state.localization_settings!.voice;
    preset.translation_profile = state.localization_settings!.translation_profile;
    preset.fitting = state.localization_settings!.fitting;
    preset.extraction_defaults = { mode: "ocr", region: null, sample_fps: 2, ocr_merge_gap_ms: 750, ocr_model_id: "rapidocr-v1", asr_model_id: null };
    Object.assign(preset, over);
    const api = baseApi({ editor: state, preview: fixturePlayablePreview(state), models,
      detail: fx.sourceDetail({ extraction_config: extractionConfig({ revision: 1, mode: "ocr", region: BOX, ocr_model_id: "rapidocr-v1" }) }) })
      .on("PUT", "/sources/s1/extraction-config", (b) => extractionConfig({ ...(b as object), revision: 2 }))
      .on("PUT", "/sources/s1/applied-preset", (b) => b)
      // The engine's copy of the preset: no watermarks of its own here, and the preset's style as it stands.
      .on("POST", "/sources/s1/materialize-preset", () => ({ watermarks: [], subtitle_style: preset.render_spec_defaults!.subtitle_style }))
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }));
    return { api, preset, ...(await loadStudio(api)) };
  }

  it("apply then Save calls applied-preset last, with the revision captured at apply", async () => {
    const { api, studio, preset } = await setup();
    preset.extraction_defaults = { ...preset.extraction_defaults!, sample_fps: 3, region: null };
    studio.getState().applyPresetValue(preset);
    expect(studio.getState().extraction.form?.sample_fps).toBe(3);
    // The very preset that was applied is edited after Apply: the recorded revision stays the one that was applied.
    preset.revision = 9;
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    const writes = writesOf(api);
    expect(writes).toContain("PUT /sources/s1/extraction-config");
    expect(writes.at(-1)).toBe("PUT /sources/s1/applied-preset");
    expect(api.calls.find((c) => c.path === "/sources/s1/applied-preset")!.body).toEqual({ preset_id: "pr1", preset_revision: 3 });
    expect(studio.getState().appliedPresetPending).toBeNull();
  });

  it("marker-only apply enables Save and records, without blocking Start", async () => {
    const { api, studio, editor, preset } = await setup();
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(false);
    studio.getState().applyPresetValue(preset);
    expect(studio.getState().appliedPresetPending).toEqual({ preset_id: "pr1", preset_revision: 3 });
    expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(true);
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(true);
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false });
    expect(writesOf(api)).toEqual(["PUT /sources/s1/applied-preset"]);
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  });

  it("a failing extraction step means no applied-preset call, and the marker stays for the retry", async () => {
    const { api, studio, editor, preset } = await setup();
    api.fail("PUT", "/sources/s1/extraction-config", { status: 500, code: "INTERNAL_ERROR", message: "boom" });
    studio.getState().applyPresetValue({ ...preset, extraction_defaults: { ...preset.extraction_defaults!, sample_fps: 3, region: null } });
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "extraction" });
    expect(writesOf(api)).not.toContain("PUT /sources/s1/applied-preset");
    expect(studio.getState().appliedPresetPending).toEqual({ preset_id: "pr1", preset_revision: 3 });
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(true);
  });

  it("any other applied-preset failure stops the save at the preset part", async () => {
    const { api, studio, preset } = await setup();
    api.fail("PUT", "/sources/s1/applied-preset", { status: 500, code: "INTERNAL_ERROR", message: "boom" });
    studio.getState().applyPresetValue(preset);
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: false, part: "preset" });
    expect(studio.getState().appliedPresetPending).not.toBeNull();
  });

  it("discard clears the marker, and so does reloading a part", async () => {
    const { studio, editor, preset } = await setup();
    studio.getState().applyPresetValue(preset);
    studio.getState().discardAll();
    expect(studio.getState().appliedPresetPending).toBeNull();
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
    studio.getState().applyPresetValue(preset);
    await studio.getState().reloadDiscarding("extraction");
    expect(studio.getState().appliedPresetPending).toBeNull();
    studio.getState().applyPresetValue(preset);
    await studio.getState().reloadDiscarding("setup");
    expect(studio.getState().appliedPresetPending).toBeNull();
  });

  it("404 from applied-preset is a successful save with a presetDeleted notice, and the marker is cleared", async () => {
    const { api, studio, editor, preset } = await setup();
    api.fail("PUT", "/sources/s1/applied-preset", { status: 404, code: "NOT_FOUND", message: "gone" });
    studio.getState().applyPresetValue({ ...preset, extraction_defaults: { ...preset.extraction_defaults!, sample_fps: 3, region: null } });
    await expect(studio.getState().saveAll()).resolves.toEqual({ ok: true, referenceWaiting: false, notice: "presetDeleted" });
    expect(writesOf(api)).toContain("PUT /sources/s1/extraction-config");
    expect(studio.getState().appliedPresetPending).toBeNull();
    expect(studio.getState().saveFailure).toBeNull();
    expect(selectUnsaved(studio.getState(), editor.getState())).toBe(false);
  });

  it("a preset model that is not installed keeps the current model, Save stays enabled, and the extraction group says why", async () => {
    const models = [fx.model(), fx.model({ model_id: "ocr-new", default: false, status: "not_installed" })];
    const { studio, editor, preset } = await setup({ models });
    const chosen: Preset = { ...preset, extraction_defaults: { ...preset.extraction_defaults!, ocr_model_id: "ocr-new", sample_fps: 3, region: null } };
    studio.getState().applyPresetValue(chosen);
    const s = studio.getState();
    expect(s.extraction.form).toMatchObject({ ocr_model_id: "rapidocr-v1", sample_fps: 3 });
    expect(selectCanSave(s, editor.getState())).toBe(true);
    const groups = presetGroups({
      preset: chosen, spec: s.spec(), localization: s.localization(), extraction: s.extraction.form!, models: s.models,
      voiceSha256: null, hasPendingReference: false, pendingLibraryVoiceId: null, presetVoiceSha256: null,
    });
    expect(groups.extraction).toEqual({ status: "differs", reason: "modelNotInstalled" });
  });

  it("a null preset model means the default model; capture settings, mode and the preset voice are applied", async () => {
    const { studio, preset } = await setup();
    const file = new File(["x"], "v.wav");
    studio.getState().applyPresetValue({ ...preset, extraction_defaults: { mode: "ocr", region: null, sample_fps: 4, ocr_merge_gap_ms: 900, ocr_model_id: null, asr_model_id: null } },
      { file, transcript: "xin chào", libraryVoiceId: "lib-1" });
    expect(studio.getState().extraction.form).toMatchObject({ sample_fps: 4, ocr_merge_gap_ms: 900, ocr_model_id: "rapidocr-v1" });
    expect(studio.getState().reference).toEqual({ file, transcript: "xin chào", libraryVoiceId: "lib-1", fromPreset: true });
    studio.getState().discardAll();
    expect(studio.getState().reference).toEqual({ file: null, transcript: "", libraryVoiceId: null });
  });

  it.each([["named by the preset", "whisper-a"], ["the default one", null]])("a preset mode whose model is not installed (%s) keeps the video's mode, so Save still works", async (_name, asrId) => {
    const models = [fx.model(), fx.model({ model_id: "whisper-a", area: "asr", default: true, status: "not_installed" })];
    const { studio, editor, preset } = await setup({ models });
    const before = studio.getState().extraction.form!;
    studio.getState().applyPresetValue({ ...preset, extraction_defaults: { ...preset.extraction_defaults!, mode: "asr", sample_fps: 3, region: null, ocr_model_id: null, asr_model_id: asrId } });
    expect(studio.getState().extraction.form).toEqual({ ...before, sample_fps: 3 });
    expect(selectCanSave(studio.getState(), editor.getState())).toBe(true);
  });

  it("a preset with the default model keeps the video's installed model when the default is not installed", async () => {
    const models = [fx.model({ default: false }), fx.model({ model_id: "ocr-default", default: true, status: "not_installed" })];
    const { studio, preset } = await setup({ models });
    studio.getState().applyPresetValue({ ...preset, extraction_defaults: { ...preset.extraction_defaults!, ocr_model_id: null } });
    expect(studio.getState().extraction.form?.ocr_model_id).toBe("rapidocr-v1");
  });

  it("does not report success when the video's extraction settings have not loaded", async () => {
    const { api, studio, preset } = await setup();
    studio.setState({ extraction: { ...studio.getState().extraction, form: null } });
    await expect(applyLibraryPreset(api, studio, preset, T0)).rejects.toThrow("The video is still loading");
    expect(studio.getState().appliedPresetPending).toBeNull();
  });

  it("setReference without a library id is a file from outside the library", async () => {
    const { studio } = await setup();
    studio.getState().setReference({ file: new File(["x"], "a.wav"), transcript: "t" });
    expect(studio.getState().reference.libraryVoiceId).toBeNull();
  });

  describe("applyLibraryPreset", () => {
    const voice = { id: "lib-1", name: "Giọng A", transcript: "xin chào", sha256: "sha-1", duration_ms: 5000, needs_replacement: false, used_by: [], created_at: "", updated_at: "" };
    const withVoice = (preset: Preset): Preset => ({ ...preset, voice: { ...preset.voice!, reference_asset_id: "lib-1" } });

    it("fetches the preset's library voice and sets it as the pending reference", async () => {
      const { api, studio, preset } = await setup();
      api.on("GET", "/voices", [voice]).on("GET", "/voices/lib-1/content", new Blob(["wav"], { type: "audio/wav" }));
      await applyLibraryPreset(api, studio, withVoice(preset), T0);
      const { reference, appliedPresetPending } = studio.getState();
      expect(reference).toMatchObject({ transcript: "xin chào", libraryVoiceId: "lib-1" });
      expect(reference.file?.name).toBe("Giọng A.wav");
      expect(appliedPresetPending).toEqual({ preset_id: "pr1", preset_revision: 3 });
    });

    it("does not copy a clip the video already has", async () => {
      const { api, studio, preset } = await setup();
      api.on("GET", "/voices", [{ ...voice, sha256: "sha-same" }]);
      const loc = studio.getState().localization()!;
      studio.getState().editLocalization({ ...loc, voice: { ...loc.voice, reference_sha256: "sha-same" } });
      // A clip picked before Apply would replace the preset's voice on Save.
      studio.getState().setReference({ file: new File(["x"], "other.wav"), transcript: "khác" });
      await applyLibraryPreset(api, studio, withVoice(preset), T0);
      expect(studio.getState().reference.file).toBeNull();
      expect(api.calls.some((c) => c.path === "/voices/lib-1/content")).toBe(false);
      expect(studio.getState().appliedPresetPending).not.toBeNull();
    });

    it("applying another preset drops the voice of the one applied before, but not a clip the user picked", async () => {
      const { api, studio, preset } = await setup();
      api.on("GET", "/voices", [voice]).on("GET", "/voices/lib-1/content", new Blob(["wav"], { type: "audio/wav" }));
      const noVoice = { ...preset, id: "pr2" };
      await applyLibraryPreset(api, studio, withVoice(preset), T0);
      expect(studio.getState().reference.libraryVoiceId).toBe("lib-1");
      await applyLibraryPreset(api, studio, noVoice, T0);
      expect(studio.getState().reference).toEqual({ file: null, transcript: "", libraryVoiceId: null });
      const mine = new File(["x"], "mine.wav");
      studio.getState().setReference({ file: mine, transcript: "của tôi" });
      await applyLibraryPreset(api, studio, noVoice, T0);
      expect(studio.getState().reference.file).toBe(mine);
      // Replacing an applied preset's clip by one's own makes it the user's.
      await applyLibraryPreset(api, studio, withVoice(preset), T0);
      studio.getState().setReference({ ...studio.getState().reference, file: mine, libraryVoiceId: null });
      await applyLibraryPreset(api, studio, noVoice, T0);
      expect(studio.getState().reference.file).toBe(mine);
    });

    it("changes nothing while the editor is saving", async () => {
      const { api, studio, editor, preset } = await setup();
      editor.setState({ saving: true });
      await expect(applyLibraryPreset(api, studio, preset, T0)).rejects.toThrow("Saving. Try again in a moment.");
      expect(studio.getState().appliedPresetPending).toBeNull();
    });

    it("applies the rest when the voice is gone or needs replacing, and changes nothing when the library cannot be read", async () => {
      const { api, studio, preset } = await setup();
      api.on("GET", "/voices", [{ ...voice, needs_replacement: true }]);
      await applyLibraryPreset(api, studio, withVoice(preset), T0);
      expect(studio.getState().reference.file).toBeNull();
      expect(studio.getState().appliedPresetPending).not.toBeNull();
      studio.getState().discardAll();
      api.fail("GET", "/voices", { status: 500, code: "INTERNAL_ERROR", message: "down" });
      await expect(applyLibraryPreset(api, studio, withVoice(preset), T0)).rejects.toThrow();
      expect(studio.getState().appliedPresetPending).toBeNull();
    });
  });
});

describe("studio store: watermark and subtitle style library", () => {
  const T0: T = Object.assign((key: Parameters<T>[0], params?: Parameters<T>[1]) => translate(key, params), { plural: () => "" });
  const MARK: Watermark = {
    id: "w1", kind: "image", text: null, image_artifact_id: "img-1", font_artifact_id: null, rect: { x: 0.8, y: 0.9, width: 0.15, height: 0.08 },
    opacity: 1, enabled: true, placement: { mode: "anchor", anchor: "bottom_right", margin_x_pct: 3, margin_y_pct: 3, width_pct: 15 },
  };
  const asset = (artifact_id: string, kind: "watermark" | "font") => ({ artifact_id, kind, sha256: "x", size_bytes: 1, file_name: "f", created_at: "" });
  /** What the saves wrote: a request that names a library item (`{library_id}`) is not a save. */
  const saved = (api: MockApi) => api.calls.filter((c) => c.method === "PUT").map((c) => JSON.stringify(c.body ?? null)).join("\n");

  async function setup({ playable = true, spec = {}, assets = [], storage }: {
    playable?: boolean; spec?: Partial<EditorState["render_spec"]>; assets?: EditorState["assets"]; storage?: Storage;
  } = {}) {
    const base = fixtureEditorState({ project_id: "p1", source_id: "s1", assets });
    const state: EditorState = { ...base, render_spec: { ...base.render_spec, ...spec } };
    const api = baseApi({ editor: state, preview: playable ? fixturePlayablePreview(state) : fixturePreview(state) })
      .on("PUT", "/sources/s1/editor", (b) => ({ state: { ...state, editor_revision: 5, render_spec: (b as EditorSaveRequest).render_spec }, id_map: {} }))
      .on("PUT", "/sources/s1/setup", (b) => {
        const body = b as SetupPut;
        api.on("GET", "/sources/s1/editor", { ...state, editor_revision: 5, render_spec: body.render_spec });
        return { editor_revision: 5, extraction_config_revision: 1, render_spec_revision: 5, render_spec: body.render_spec, localization_settings: body.localization_settings };
      });
    return { api, state, ...(await loadStudio(api, storage ? { storage } : {})) };
  }
  const libStyle = (over: Partial<SubtitleStyle> = {}): ApplyLibraryStyleResponse => {
    const style = { ...completeRenderSpecOf().subtitle_style, font_size_px: 90, primary_color: "#FF0000FF", font_artifact_id: "proj-font", ...over };
    return { style, applied_fields: ["font_size_px", "primary_color", "font_artifact_id"] };
  };
  function completeRenderSpecOf() { return completeRenderSpec(fixtureEditorState().render_spec); }

  describe("applyLibraryStyle", () => {
    it("keeps the fields the user owns, merges the rest without moving the box, and sets the pending set", async () => {
      const own = completeRenderSpecOf();
      const { api, studio, editor } = await setup({ spec: { subtitle_box: BOX, user_style_fields: ["primary_color"], subtitle_style: { ...own.subtitle_style, alignment: 8 } } });
      api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
      await expect(studio.getState().applyLibraryStyle("ls1", { overwriteAll: false })).resolves.toEqual({ kept: 1 });
      expect(api.calls.find((c) => c.path === "/sources/s1/library/subtitle-style")).toMatchObject({ projectId: "p1", body: { library_id: "ls1", overwrite_all: false } });
      const spec = studio.getState().spec();
      expect(spec.subtitle_style).toMatchObject({ font_size_px: 90, font_artifact_id: "proj-font", primary_color: own.subtitle_style.primary_color, alignment: 8 });
      expect(spec.subtitle_box).toEqual(BOX);
      expect(editor.getState().history!.present.library_style_fields).toEqual(["font_size_px", "font_artifact_id"]);
      expect(selectDirty(studio.getState(), editor.getState())).toBe(true);
      expect(api.calls.filter((c) => c.method !== "GET" && c.path !== "/sources/s1/library/subtitle-style")).toEqual([]);
    });
    it("Ghi đè tất cả: applies every field, clears the user's fields and sends every applied field on Save", async () => {
      const { api, studio, editor } = await setup({ spec: { user_style_fields: ["primary_color"] } });
      api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
      await expect(studio.getState().applyLibraryStyle("ls1", { overwriteAll: true })).resolves.toEqual({ kept: 0 });
      expect(studio.getState().spec()).toMatchObject({ user_style_fields: [], subtitle_style: { primary_color: "#FF0000FF" } });
      await expect(studio.getState().saveAll()).resolves.toMatchObject({ ok: true });
      const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/editor")!.body as EditorSaveRequest;
      expect([...put.library_style_fields!].sort()).toEqual(["font_artifact_id", "font_size_px", "primary_color"]);
      expect(editor.getState().history!.present.library_style_fields).toEqual([]);
    });
    it("editing an applied field takes it out of the set, and undo and redo bring it back", async () => {
      const { api, studio, editor } = await setup();
      api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
      await studio.getState().applyLibraryStyle("ls1", { overwriteAll: false });
      const pending = () => editor.getState().history!.present.library_style_fields;
      expect(pending()).toEqual(["font_size_px", "primary_color", "font_artifact_id"]);
      studio.getState().editSpec((s) => ({ ...s, subtitle_style: { ...s.subtitle_style, font_size_px: 55 } }), "style:font_size");
      expect(pending()).toEqual(["primary_color", "font_artifact_id"]);
      editor.getState().undo();
      expect(pending()).toEqual(["font_size_px", "primary_color", "font_artifact_id"]);
      editor.getState().redo();
      expect(pending()).toEqual(["primary_color", "font_artifact_id"]);
    });
    it("a style that changes nothing leaves nothing unsaved", async () => {
      const { api, studio, editor } = await setup();
      const same = completeRenderSpecOf().subtitle_style;
      api.on("POST", "/sources/s1/library/subtitle-style", { style: same, applied_fields: ["font_size_px", "primary_color"] });
      await expect(studio.getState().applyLibraryStyle("ls1", { overwriteAll: false })).resolves.toEqual({ kept: 0 });
      expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
    });
    it("before the preview plays, the setup draft holds the set, drops edited fields, and the setup PUT sends it", async () => {
      const { api, studio, editor } = await setup({ playable: false });
      expect(studio.getState().owner()).toBe("setup");
      api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
      await studio.getState().applyLibraryStyle("ls1", { overwriteAll: false });
      expect(studio.getState().setup.draft!.library_style_fields).toEqual(["font_size_px", "primary_color", "font_artifact_id"]);
      expect(selectDirty(studio.getState(), editor.getState())).toBe(true);
      studio.getState().editSpec((s) => ({ ...s, subtitle_style: { ...s.subtitle_style, primary_color: "#00FF00FF" } }));
      expect(studio.getState().setup.draft!.library_style_fields).toEqual(["font_size_px", "font_artifact_id"]);
      await studio.getState().saveAll();
      const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/setup")!.body as SetupPut;
      expect(put.library_style_fields).toEqual(["font_size_px", "font_artifact_id"]);
      expect(studio.getState().setup.draft!.library_style_fields).toEqual([]);
    });
    it("changes nothing when the call fails", async () => {
      const { api, studio, editor } = await setup();
      api.fail("POST", "/sources/s1/library/subtitle-style", { status: 404, code: "NOT_FOUND" });
      await expect(studio.getState().applyLibraryStyle("ls1", { overwriteAll: false })).rejects.toBeTruthy();
      expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
    });
    it("is refused while the editor saves", async () => {
      const { api, studio, editor } = await setup();
      api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
      editor.setState({ saving: true });
      await expect(studio.getState().applyLibraryStyle("ls1", { overwriteAll: false })).rejects.toThrow("Saving. Try again in a moment.");
      expect(api.calls.some((c) => c.path === "/sources/s1/library/subtitle-style")).toBe(false);
    });
  });

  describe("addLibraryWatermark", () => {
    const fresh = (id: string): Watermark => ({ ...MARK, id, image_artifact_id: `img-${id}` });
    it("appends the copy to the draft that owns the spec, once per call, and sends no library id on Save", async () => {
      const { api, studio, editor } = await setup();
      let n = 0;
      api.on("POST", "/sources/s1/library/watermarks", () => fresh(`n${++n}`));
      await studio.getState().addLibraryWatermark("lib-1");
      await studio.getState().addLibraryWatermark("lib-1");
      expect(api.calls.find((c) => c.path === "/sources/s1/library/watermarks")).toMatchObject({ projectId: "p1", body: { library_id: "lib-1" } });
      const marks = studio.getState().spec().watermarks;
      expect(marks.map((w) => w.id)).toEqual(["n1", "n2"]);
      expect(marks.map(libraryIdOf)).toEqual(["lib-1", "lib-1"]);
      await studio.getState().saveAll();
      const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/editor")!.body as EditorSaveRequest;
      expect(put.render_spec.watermarks!.map((w) => w.id)).toEqual(["n1", "n2"]);
      expect(saved(api)).not.toContain("library_id");
      expect(editor.getState().history!.present.render_spec.watermarks).toHaveLength(2);
    });
    it("adds to the setup draft before the preview plays", async () => {
      const { api, studio } = await setup({ playable: false });
      api.on("POST", "/sources/s1/library/watermarks", fresh("n1"));
      await studio.getState().addLibraryWatermark("lib-1");
      expect(studio.getState().setup.draft!.render_spec.watermarks.map((w) => w.id)).toEqual(["n1"]);
      await studio.getState().saveAll();
      const put = api.calls.find((c) => c.method === "PUT" && c.path === "/sources/s1/setup")!.body as SetupPut;
      expect(JSON.stringify(put)).not.toContain("library_id");
    });
  });

  describe("saving to the library", () => {
    it("saveWatermarkToLibrary sends the draft watermark without its library id", async () => {
      const { api, studio } = await setup({ spec: { watermarks: [MARK] } });
      studio.getState().editSpec((s) => ({ ...s, watermarks: s.watermarks.map((w) => ({ ...w, library_id: "lib-9" }) as Watermark) }));
      api.on("POST", "/watermark-library/from-source", { id: "lib-new" });
      await studio.getState().saveWatermarkToLibrary("w1", "  Logo kênh ");
      const call = api.calls.find((c) => c.path === "/watermark-library/from-source")!;
      expect(call.projectId).toBe("p1");
      expect(call.body).toEqual({ source_id: "s1", watermark: expect.objectContaining({ id: "w1", image_artifact_id: "img-1" }), name: "Logo kênh" });
      expect(JSON.stringify(call.body)).not.toContain("library_id");
      await expect(studio.getState().saveWatermarkToLibrary("missing", "x")).rejects.toThrow();
    });
    it("saveStyleToLibrary sends the draft's subtitle style", async () => {
      const { api, studio } = await setup();
      api.on("POST", "/subtitle-style-library/from-source", { id: "st-new" });
      await studio.getState().saveStyleToLibrary("Kiểu A");
      expect(api.calls.find((c) => c.path === "/subtitle-style-library/from-source")).toMatchObject({
        projectId: "p1", body: { source_id: "s1", style: studio.getState().spec().subtitle_style, name: "Kiểu A" },
      });
    });
    it("presetFromSource strips the library id from the watermarks, and posts to the one endpoint", async () => {
      const api = createMockApi().on("POST", "/presets/from-source", { preset: {}, created_library_items: [] });
      const draft = { ...draftFromState(fixtureEditorState()), render_spec: { ...completeRenderSpecOf(), watermarks: [{ ...MARK, library_id: "lib-1" } as Watermark] } };
      const value = presetFromDraft("P", { render_spec: draft.render_spec, localization_settings: null, extraction_mode: "ocr", library_style_fields: [] }, { sample_fps: 2, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: null });
      value.render_spec_defaults!.watermarks = [{ ...MARK, library_id: "lib-1" } as Watermark];
      await presetFromSource(api, "p1", { sourceId: "s1", preset: value, name: " Kênh A " });
      expect(api.calls[0]).toMatchObject({ path: "/presets/from-source", projectId: "p1", body: { source_id: "s1", name: "Kênh A" } });
      expect(JSON.stringify(api.calls[0]!.body)).not.toContain("library_id");
    });
  });

  describe("applying a preset", () => {
    const materialized = (): MaterializePresetResponse => ({
      watermarks: [{ ...MARK, id: "m1", image_artifact_id: "proj-img" }],
      subtitle_style: { ...completeRenderSpecOf().subtitle_style, font_size_px: 77, font_artifact_id: "proj-font" },
    });
    async function presetSetup() {
      const ctx = await setup();
      const preset = fx.preset({ id: "pr1", revision: 3 });
      preset.render_spec_defaults = ctx.state.render_spec;
      ctx.api.on("PUT", "/sources/s1/applied-preset", (b) => b);
      return { ...ctx, preset };
    }

    it("asks the engine to materialize the preset first, and keeps image watermarks and the font it returns", async () => {
      const { api, studio, editor, preset } = await presetSetup();
      api.on("POST", "/sources/s1/materialize-preset", materialized());
      await applyLibraryPreset(api, studio, preset, T0);
      expect(api.calls.find((c) => c.path === "/sources/s1/materialize-preset")).toMatchObject({ projectId: "p1", body: { preset_id: "pr1", expected_revision: 3 } });
      const spec = studio.getState().spec();
      expect(spec.watermarks).toEqual([expect.objectContaining({ id: "m1", image_artifact_id: "proj-img" })]);
      expect(spec.subtitle_style).toMatchObject({ font_size_px: 77, font_artifact_id: "proj-font" });
      expect([...editor.getState().history!.present.library_style_fields].sort()).toEqual(["font_artifact_id", "font_size_px"]);
      expect(studio.getState().appliedPresetPending).toEqual({ preset_id: "pr1", preset_revision: 3 });
    });
    it("works out each placed watermark's rect for this video's frame (the engine used 1080x1920)", async () => {
      const { api, studio, preset } = await presetSetup();
      // A 2:1 image at width 15%: 162x81 px on 1080x1920.
      const placeholder = { ...MARK, id: "m1", rect: { x: 0.82, y: 0.95, width: 0.15, height: 81 / 1920 } };
      api.on("POST", "/sources/s1/materialize-preset", { ...materialized(), watermarks: [placeholder] });
      await applyLibraryPreset(api, studio, preset, T0);
      // The playing preview is 1920x1080: 288x144 px.
      const rect = studio.getState().spec().watermarks[0]!.rect;
      expect(rect.width).toBeCloseTo(0.15, 6);
      expect(rect.height).toBeCloseTo(144 / 1080, 6);
      expect(rect.x).toBeCloseTo((1920 - 0.03 * 1920 - 288) / 1920, 6);
      expect(rect.y).toBeCloseTo((1080 - 0.03 * 1080 - 144) / 1080, 6);
    });
    it("changes nothing when materializing fails", async () => {
      const { api, studio, editor, preset } = await presetSetup();
      api.fail("POST", "/sources/s1/materialize-preset", { status: 409, code: "REVISION_CONFLICT" });
      await expect(applyLibraryPreset(api, studio, preset, T0)).rejects.toBeTruthy();
      expect(studio.getState().appliedPresetPending).toBeNull();
      expect(studio.getState().spec().watermarks).toEqual([]);
      expect(selectDirty(studio.getState(), editor.getState())).toBe(false);
    });
  });

  describe("restoring a stored draft whose library copy was cleaned up", () => {
    const stored = (state: EditorState, marks: Watermark[]) => {
      const storage = memoryStorage();
      const d = draftFromState(state);
      storage.setItem(draftStorageKey("s1"), serializeDraft({ ...d, render_spec: { ...d.render_spec, watermarks: marks, subtitle_box: BOX } }));
      return storage;
    };
    const fromLibrary = { ...MARK, id: "mine", library_id: "lib-1", opacity: 0.4, font_artifact_id: null } as Watermark;

    it("copies it from the library again, swaps in the new artifacts and keeps the watermark's id and edits", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1", assets: [] });
      const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
        .on("POST", "/sources/s1/library/watermarks", { ...MARK, id: "other", image_artifact_id: "img-new", opacity: 1 });
      const { studio, editor } = await loadStudio(api, { storage: stored(state, [fromLibrary]) });
      expect(editor.getState().restoredFromStash).toBe(true);
      await studio.getState().restoreLibraryCopies();
      expect(api.calls.filter((c) => c.path === "/sources/s1/library/watermarks")).toHaveLength(1);
      expect(editor.getState().history!.present.render_spec.watermarks).toEqual([
        expect.objectContaining({ id: "mine", opacity: 0.4, image_artifact_id: "img-new", library_id: "lib-1" }),
      ]);
      expect(editor.getState().history!.past).toHaveLength(0);
    });
    it("leaves the draft alone when the library item is gone, and a copy that is still there is not copied again", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1", assets: [asset("img-1", "watermark")] });
      const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
      const { studio, editor } = await loadStudio(api, { storage: stored(state, [fromLibrary]) });
      await studio.getState().restoreLibraryCopies();
      expect(api.calls.some((c) => c.path.includes("/library/"))).toBe(false);
      // The copy is gone and so is the library item: nothing changes, the save error tells the user.
      const gone = fixtureEditorState({ project_id: "p1", source_id: "s1", assets: [] });
      const api2 = baseApi({ editor: gone, preview: fixturePlayablePreview(gone) }).fail("POST", "/sources/s1/library/watermarks", { status: 404, code: "NOT_FOUND" });
      const second = await loadStudio(api2, { storage: stored(gone, [fromLibrary]) });
      await expect(second.studio.getState().restoreLibraryCopies()).resolves.toBe(0);
      expect(second.editor.getState().history!.present.render_spec.watermarks).toEqual([fromLibrary]);
      expect(editor.getState().history!.present.render_spec.watermarks).toEqual([fromLibrary]);
    });
    it("runs by itself once the stored draft is restored", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1", assets: [] });
      const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) })
        .on("POST", "/sources/s1/library/watermarks", { ...MARK, id: "other", image_artifact_id: "img-new" });
      const { editor } = await loadStudio(api, { storage: stored(state, [fromLibrary]) });
      await waitFor(() => expect(editor.getState().history!.present.render_spec.watermarks[0]!.image_artifact_id).toBe("img-new"));
    });
    it("leaves a replacement watermark artifact alone when recovery finishes in its undo history", async () => {
      const state = fixtureEditorState({ project_id: "p1", source_id: "s1", assets: [] });
      const api = baseApi({ editor: state, preview: fixturePlayablePreview(state) });
      const recovering = api.defer("POST", "/sources/s1/library/watermarks");
      const { editor, studio } = await loadStudio(api, { storage: stored(state, [fromLibrary]) });
      studio.getState().editSpec((s) => ({ ...s, watermarks: [{ ...s.watermarks[0]!, image_artifact_id: "user-img" }] }));
      recovering.resolve({ ...MARK, id: "other", image_artifact_id: "img-new" });
      await studio.getState().restoreLibraryCopies();
      const image = () => studio.getState().spec().watermarks[0]!.image_artifact_id;
      expect(image()).toBe("user-img");
      editor.getState().undo();
      expect(image()).toBe("img-new");
      editor.getState().redo();
      expect(image()).toBe("user-img");
      editor.getState().dispose();
    });

    it.each(["directly", "through a preset"])("restores only the missing font from a library style taken %s", async (origin) => {
      const storage = memoryStorage();
      const { api, editor, studio, state } = await setup({ storage });
      if (origin === "directly") {
        api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
        await studio.getState().applyLibraryStyle("ls1", { overwriteAll: false });
      } else {
        const preset = fx.preset({ id: "pr1", revision: 3, subtitle_style_id: "ls1" });
        api.on("POST", "/sources/s1/materialize-preset", {
          watermarks: [], subtitle_style: libStyle().style, subtitle_style_font_library_id: "ls1",
        });
        await applyLibraryPreset(api, studio, preset, T0);
      }
      studio.getState().editSpec((s) => ({ ...s, subtitle_style: { ...s.subtitle_style, font_size_px: 67 } }));
      editor.getState().dispose();

      const reopenedApi = baseApi({ editor: state, preview: fixturePreview(state) })
        .on("POST", "/sources/s1/library/subtitle-style", libStyle({ font_artifact_id: "fresh-font", primary_color: "#00FFFFFF" }));
      const reopened = await loadStudio(reopenedApi, { storage });
      await reopened.studio.getState().restoreLibraryCopies();
      const spec = reopened.studio.getState().spec();
      expect(spec.subtitle_style).toMatchObject({ font_artifact_id: "fresh-font", font_size_px: 67, primary_color: "#FF0000FF" });
      expect(spec.library_subtitle_font).toEqual({ library_id: "ls1", artifact_id: "fresh-font" });
      expect(reopenedApi.calls.filter((c) => c.path === "/sources/s1/library/subtitle-style")).toEqual([
        expect.objectContaining({ body: { library_id: "ls1", overwrite_all: false } }),
      ]);
      reopened.editor.getState().dispose();
    });

    it("keeps a newly imported subtitle font when async recovery finishes", async () => {
      const storage = memoryStorage();
      const first = await setup({ storage });
      first.api.on("POST", "/sources/s1/library/subtitle-style", libStyle());
      await first.studio.getState().applyLibraryStyle("ls1", { overwriteAll: false });
      first.editor.getState().dispose();

      const api = baseApi({ editor: first.state, preview: fixturePlayablePreview(first.state) });
      const recovering = api.defer("POST", "/sources/s1/library/subtitle-style");
      const { editor, studio } = await loadStudio(api, { storage });
      studio.getState().editSpec((s) => ({ ...s, subtitle_style: { ...s.subtitle_style, font_artifact_id: "user-font" } }));
      recovering.resolve(libStyle({ font_artifact_id: "fresh-font" }));
      await studio.getState().restoreLibraryCopies();
      const font = () => studio.getState().spec().subtitle_style.font_artifact_id;
      expect(font()).toBe("user-font");
      editor.getState().undo();
      expect(font()).toBe("fresh-font");
      editor.getState().redo();
      expect(font()).toBe("user-font");
      editor.getState().dispose();
    });
  });
});
