import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createEditorStore,
  EditorConflictError,
} from "@/features/editor/store";
import { draftFromState, patchSegment } from "@/features/editor/model";
import type { EditorPersistence } from "@/features/editor/project-persistence";
import type { JobEvent } from "@/lib/api/types";
import { fixtureEditorState, fixturePreview } from "./fixtures";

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
        voice_track: { state: "current", artifact_id: "voice-new" },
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
