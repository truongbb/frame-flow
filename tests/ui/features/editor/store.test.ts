import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createEditorStore,
  EditorConflictError,
} from "@/features/editor/store";
import { draftFromState, isDirty, patchSegment, updateSubtitleStyle } from "@/features/editor/model";
import type { EditorPersistence } from "@/features/editor/project-persistence";
import type { JobEvent } from "@/lib/api/types";
import { fixtureEditorState, fixturePreview } from "./fixtures";
import { generateAllVoices } from "@/features/editor/actions";
import { createMockApi } from "../../support/mock-api";

function fixture() {
  let state = fixtureEditorState();
  const p: EditorPersistence = {
    load: vi.fn(async () => state),
    loadPreview: vi.fn(async () => fixturePreview(state)),
    save: vi.fn(async () => ({
      kind: "saved" as const,
      state: { ...state, editor_revision: 5 },
      idMap: {},
    })),
    stash: vi.fn(),
    readStash: vi.fn(() => null),
    clearStash: vi.fn(),
    readUnsupportedStash: vi.fn(() => null),
    clearUnsupportedStash: vi.fn(),
  };
  const store = createEditorStore({
    persistence: p,
    sourceId: state.source_id,
    stashDelayMs: 10,
  });
  return {
    p,
    store,
    update: (next: typeof state) => {
      state = next;
    },
  };
}
afterEach(() => vi.useRealTimers());
describe("editor store safety", () => {
  it("finishes opening when a stopped voice job refreshes during the initial load", async () => {
    vi.useFakeTimers();
    const { store, p } = fixture();
    let resolve!: (value: ReturnType<typeof fixtureEditorState>) => void;
    p.load = vi.fn()
      .mockImplementationOnce(() => new Promise((done) => { resolve = done; }))
      .mockResolvedValue(fixtureEditorState());
    const loading = store.getState().load();
    store.getState().onJobEvent({ source_video_id: "src-1", state: "failed" });
    await vi.advanceTimersByTimeAsync(50);
    resolve(fixtureEditorState());
    await loading;
    await vi.advanceTimersByTimeAsync(50);
    expect(store.getState().status).toBe("ready");
    expect(store.getState().history?.present.segments).toHaveLength(3);
    store.getState().dispose();
  });
  it("saves reviewed Vietsub before queuing all voices with the saved revision", async () => {
    const { store, p } = fixture();
    const api = createMockApi().on("POST", "/sources/src-1/voice", { job_id: "voice1", segment_ids: ["a"] });
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "Reviewed Vietnamese" }));
    await generateAllVoices(api, store, "proj-1", "src-1");
    expect(p.save).toHaveBeenCalledOnce();
    expect(api.calls).toEqual([expect.objectContaining({ path: "/sources/src-1/voice", body: { expected_editor_revision: 5, segment_ids: ["a", "b", "c"], acknowledge_possible_charge: false } })]);
    store.getState().dispose();
  });
  it("generates only enabled segments that have Vietnamese text", async () => {
    const { store, update } = fixture();
    const state = fixtureEditorState();
    state.segments[1].voice_enabled = false;
    state.segments[2].translated_text = "  ";
    update(state);
    const api = createMockApi().on("POST", "/sources/src-1/voice", { job_id: "voice1", segment_ids: ["a"] });
    await store.getState().load();
    await generateAllVoices(api, store, "proj-1", "src-1");
    expect(api.calls[0].body).toMatchObject({ segment_ids: ["a"] });
    store.getState().dispose();
  });
  it("uses the segments of the save it just made, not the ones loaded before it", async () => {
    const { store, p } = fixture();
    const api = createMockApi().on("POST", "/sources/src-1/voice", { job_id: "voice1", segment_ids: ["a"] });
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "Reviewed Vietnamese" }));
    const after = fixtureEditorState();
    after.editor_revision = 5;
    after.segments[0].id = "a2"; // the save replaced a segment
    after.segments[1].voice_enabled = false;
    p.save = vi.fn(async () => ({ kind: "saved" as const, state: after, idMap: { a: "a2" } }));
    await generateAllVoices(api, store, "proj-1", "src-1");
    expect(api.calls[0].body).toMatchObject({ expected_editor_revision: 5, segment_ids: ["a2", "c"] });
    store.getState().dispose();
  });
  it("does not generate voice when saving the reviewed text conflicts", async () => {
    const { store, p } = fixture();
    const api = createMockApi();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "Reviewed Vietnamese" }));
    p.save = vi.fn(async () => ({ kind: "conflict" as const, currentRevision: 9 }));
    await expect(generateAllVoices(api, store, "proj-1", "src-1")).rejects.toBeInstanceOf(EditorConflictError);
    expect(api.calls).toHaveLength(0);
    store.getState().dispose();
  });
  it("clears an old backup after undo returns to the saved draft", async () => {
    vi.useFakeTimers();
    const { store, p } = fixture();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "temporary" }));
    await vi.advanceTimersByTimeAsync(10);
    expect(p.stash).toHaveBeenCalled();
    store.getState().undo();
    await vi.advanceTimersByTimeAsync(10);
    expect(p.clearStash).toHaveBeenCalled();
    store.getState().dispose();
  });
  it("refreshes clean text and per-line voice after a job finishes at the same editor revision", async () => {
    vi.useFakeTimers();
    const { store, update } = fixture();
    await store.getState().load();
    const next = fixtureEditorState();
    next.segments[0] = { ...next.segments[0], translated_text: "shortened", voice: { state: "ready", voice_artifact_id: "row", artifact_id: "audio", duration_ms: 1000 } };
    update(next);
    store.getState().onJobEvent({ source_video_id: "src-1", state: "waiting_review" } as JobEvent);
    await vi.advanceTimersByTimeAsync(50);
    expect(store.getState().history?.present.segments[0]).toMatchObject({ translated_text: "shortened", committed: { voice: { artifact_id: "audio" } } });
    store.getState().dispose();
  });
  it("restores a persisted dirty draft and flags conflict against a newer revision", async () => {
    const { store, p } = fixture();
    const dirty = patchSegment(
      draftFromState({ ...fixtureEditorState(), editor_revision: 3 }),
      "a",
      { translated_text: "kept" },
    );
    p.readStash = () => dirty;
    await store.getState().load();
    expect(store.getState().history?.present.segments[0].translated_text).toBe(
      "kept",
    );
    expect(store.getState().conflict).toEqual({ currentRevision: 4 });
    await expect(store.getState().ensureSaved()).rejects.toBeInstanceOf(
      EditorConflictError,
    );
    expect(p.save).not.toHaveBeenCalled();
    store.getState().dispose();
  });
  it("a successful save resets undo and a new edit clears redo", async () => {
    const { store } = fixture();
    await store.getState().load();
    store
      .getState()
      .apply((d) => patchSegment(d, "a", { translated_text: "changed" }));
    await store.getState().save();
    store.getState().undo();
    expect(store.getState().history?.present.expected_editor_revision).toBe(5);
    store
      .getState()
      .apply((d) => patchSegment(d, "a", { translated_text: "second" }));
    store.getState().undo();
    store
      .getState()
      .apply((d) => patchSegment(d, "a", { translated_text: "third" }));
    expect(store.getState().history?.future).toHaveLength(0);
    store.getState().dispose();
  });
  it("keeps and stashes the exact draft when a save conflicts", async () => {
    const { store, p } = fixture();
    await store.getState().load();
    store
      .getState()
      .apply((d) => patchSegment(d, "a", { translated_text: "my changes" }));
    p.save = vi.fn(async () => ({
      kind: "conflict" as const,
      currentRevision: 9,
    }));
    const before = store.getState().history?.present;
    await store.getState().save();
    expect(store.getState().history?.present).toBe(before);
    expect(p.stash).toHaveBeenLastCalledWith(before);
    expect(store.getState().copyDraftText()).toContain("my changes");
    store.getState().dispose();
  });
  it("refreshes derived voice output on equal editor revision without dropping dirty text", async () => {
    vi.useFakeTimers();
    const { store, p, update } = fixture();
    await store.getState().load();
    store
      .getState()
      .apply((d) => patchSegment(d, "a", { translated_text: "kept" }));
    update({
      ...fixtureEditorState(),
      dependencies: {
        ...fixtureEditorState().dependencies,
        voice_track: { engine_changed: false, state: "current", artifact_id: "voice-new" },
      },
    });
    store
      .getState()
      .onJobEvent({ source_video_id: "src-1", state: "completed" } as JobEvent);
    await vi.advanceTimersByTimeAsync(50);
    expect(p.load).toHaveBeenCalledTimes(2);
    expect(
      store.getState().derivedResources?.preview.voice_track.artifact_id,
    ).toBe("voice-new");
    expect(store.getState().history?.present.segments[0].translated_text).toBe(
      "kept",
    );
    store.getState().dispose();
  });
});

describe("AI layout change under a dirty draft", () => {
  it("a refresh at the same revision (e.g. on AI unlock) flags a layout conflict and blocks save", async () => {
    vi.useFakeTimers();
    const { store, p, update } = fixture();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "sửa tay" }));
    const server = fixtureEditorState();
    update({ ...server, render_spec: { ...server.render_spec, subtitle_box: { x: 0.1, y: 0.8, width: 0.8, height: 0.1 } } });
    store.getState().refreshResources();
    await vi.advanceTimersByTimeAsync(100);
    expect(store.getState().layoutConflict).not.toBeNull();
    await expect(store.getState().save()).rejects.toBeInstanceOf(EditorConflictError);
    expect(p.save).not.toHaveBeenCalled();
    store.getState().resolveLayoutConflict("take_server");
    expect(store.getState().layoutConflict).toBeNull();
    expect(store.getState().history?.present.render_spec.subtitle_box).toEqual({ x: 0.1, y: 0.8, width: 0.8, height: 0.1 });
    await store.getState().save();
    expect(p.save).toHaveBeenCalledTimes(1);
    store.getState().dispose();
  });
});

describe("rebase, conflict and discard", () => {
  it("rebaseOnto moves past, present and future onto the server revision", async () => {
    const { store } = fixture();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "hai" }));
    store.getState().undo();
    const server = { ...store.getState().derivedResources!.editor, editor_revision: 5 };
    expect(store.getState().rebaseOnto(server, { spec: true, localization: true })).toBe("rebased");
    const h = store.getState().history!;
    for (const d of [...h.past, h.present, ...h.future]) expect(d.expected_editor_revision).toBe(5);
    expect(store.getState().derivedResources!.editor.editor_revision).toBe(5);
    expect(store.getState().serverAhead).toBe(false);
    store.getState().redo();
    expect(store.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("hai");
  });
  it("rebaseOnto refuses a different active extraction", async () => {
    const { store } = fixture();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
    const server = { ...store.getState().derivedResources!.editor, editor_revision: 5, active_extraction_id: "x2" };
    expect(store.getState().rebaseOnto(server, { spec: true, localization: true })).toBe("conflict");
    expect(store.getState().conflict).toEqual({ currentRevision: 5 });
    expect(store.getState().history!.present.expected_editor_revision).toBe(4);   // draft untouched
  });
  it("markConflict sets conflict and stashes the draft", async () => {
    const { store, p } = fixture();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
    store.getState().markConflict(7);
    expect(store.getState().conflict).toEqual({ currentRevision: 7 });
    expect(p.stash).toHaveBeenLastCalledWith(store.getState().history!.present);
  });
  it("discardDraft clears the stash and dispose does not write it back", async () => {
    const { store, p } = fixture();
    await store.getState().load();
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "một" }));
    store.getState().discardDraft();
    vi.mocked(p.stash).mockClear();
    store.getState().dispose();
    expect(p.clearStash).toHaveBeenCalled();
    expect(p.stash).not.toHaveBeenCalled();
    expect(isDirty(store.getState().history!.present)).toBe(false);
  });
});

describe("editor store lock", () => {
  it("ignores edits, undo and redo while locked, and keeps a backward-compatible default", async () => {
    const { store } = fixture();
    await store.getState().load();
    expect(store.getState().locked).toBe(false);
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "x" }));
    store.getState().setLocked(true);
    store.getState().apply((d) => patchSegment(d, "a", { translated_text: "y" }));
    store.getState().undo();
    expect(store.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("x");
    store.getState().setLocked(false);
    store.getState().undo();
    expect(store.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("một");
    store.getState().setLocked(true);
    store.getState().redo();
    expect(store.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("một");
    store.getState().setLocked(false);
    store.getState().redo();
    expect(store.getState().history!.present.segments.find((s) => s.id === "a")?.translated_text).toBe("x");
  });
});

describe("applied style fields and library copies in the editor draft", () => {
  const MARK = {
    id: "w1", kind: "image" as const, text: null, image_artifact_id: "old-img", font_artifact_id: null, library_id: "lib-1",
    rect: { x: 0.8, y: 0.9, width: 0.15, height: 0.08 }, opacity: 1, enabled: true,
  };

  it("undo and redo restore the pending set, and a save starts the next draft with none", async () => {
    const { store } = fixture();
    await store.getState().load();
    store.getState().apply((d) => ({ ...d, library_style_fields: ["font_size_px"] }));
    store.getState().apply((d) => updateSubtitleStyle(d, { font_size_px: 61 }));
    expect(store.getState().history?.present.library_style_fields).toEqual([]);
    store.getState().undo();
    expect(store.getState().history?.present.library_style_fields).toEqual(["font_size_px"]);
    store.getState().redo();
    expect(store.getState().history?.present.library_style_fields).toEqual([]);
    store.getState().undo();
    expect(isDirty(store.getState().history!.present)).toBe(true);
    await store.getState().save();
    expect(store.getState().history?.present.library_style_fields).toEqual([]);
    store.getState().dispose();
  });
  it("an ownership-only change is stashed like any unsaved edit, and taking the server's layout drops it", async () => {
    vi.useFakeTimers();
    const { store, p, update } = fixture();
    await store.getState().load();
    store.getState().apply((d) => ({ ...d, library_style_fields: ["primary_color"] }));
    await vi.advanceTimersByTimeAsync(20);
    expect(p.stash).toHaveBeenCalledWith(expect.objectContaining({ library_style_fields: ["primary_color"] }));
    const server = fixtureEditorState();
    update({ ...server, render_spec: { ...server.render_spec, subtitle_box: { x: 0.1, y: 0.8, width: 0.8, height: 0.1 } } });
    store.getState().refreshResources();
    await vi.advanceTimersByTimeAsync(100);
    expect(store.getState().layoutConflict).not.toBeNull();
    store.getState().resolveLayoutConflict("take_server");
    expect(store.getState().history?.present.library_style_fields).toEqual([]);
    store.getState().dispose();
  });
  it("swaps a watermark's artifacts in every step of the history, without a new undo step", async () => {
    const { store } = fixture();
    await store.getState().load();
    store.getState().apply((d) => ({ ...d, render_spec: { ...d.render_spec, watermarks: [MARK] } }));
    store.getState().apply((d) => ({ ...d, render_spec: { ...d.render_spec, watermarks: [{ ...MARK, opacity: 0.5 }] } }));
    store.getState().undo();
    store.getState().swapWatermarkArtifacts("w1", { image_artifact_id: "new-img", font_artifact_id: null });
    const h = store.getState().history!;
    expect(h.present.render_spec.watermarks[0]).toMatchObject({ image_artifact_id: "new-img", opacity: 1 });
    expect(h.future[0]!.render_spec.watermarks[0]).toMatchObject({ image_artifact_id: "new-img", opacity: 0.5 });
    expect(h.past).toHaveLength(1);
    expect(h.past[0]!.render_spec.watermarks).toEqual([]);
    store.getState().dispose();
  });
});
