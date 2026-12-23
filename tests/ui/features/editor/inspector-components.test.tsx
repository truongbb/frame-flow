import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AudioInspector } from "@/features/editor/AudioInspector";
import { createEditorStore } from "@/features/editor/store";
import type { EditorPersistence } from "@/features/editor/project-persistence";
import { fixtureEditorState, fixturePreview } from "./fixtures";
import { createMockApi } from "../../support/mock-api";
import { ApproximationNotice } from "@/features/editor/ApproximationNotice";
import { patchSegment } from "@/features/editor/model";
import { useSyncStore } from "@/features/jobs/sync-store";
import { fx } from "../../support/fixtures";

it("saves pending edits then rebuilds a stale track from existing audio without requesting synthesis", async () => {
  const initial = fixtureEditorState();
  initial.dependencies.voice_track = { engine_changed: false, state: "stale", artifact_id: "old-track" };
  const { store, persistence } = storeFor(initial);
  await store.getState().load();
  store.getState().apply((d) => patchSegment(d, "a", { voice_enabled: false }));
  vi.mocked(persistence.save).mockResolvedValue({ kind: "saved", state: { ...initial, editor_revision: 5 }, idMap: {} });
  const api = createMockApi();
  const pending = api.defer("POST", "/sources/src-1/voice");
  render(<ApproximationNotice store={store} api={api} projectId="proj-1" sourceId="src-1" />);
  fireEvent.click(screen.getByRole("button", { name: "Rebuild voice track" }));
  expect(screen.getByRole("button", { name: "Rebuilding voice…" })).toBeDisabled();
  await waitFor(() => expect(api.calls).toHaveLength(1));
  expect(persistence.save).toHaveBeenCalledOnce();
  expect(api.calls[0]).toMatchObject({ path: "/sources/src-1/voice", body: { expected_editor_revision: 5, segment_ids: [], acknowledge_possible_charge: false } });
  pending.resolve({ job_id: "rebuild-job", segment_ids: [] });
  await waitFor(() => expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeDisabled());
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "rebuild-job", kind: "tts", revision: 2, state: "completed" })); });
  await waitFor(() => expect(screen.getByRole("button", { name: "Rebuild voice track" })).toBeEnabled());
  store.getState().dispose();
});

it("regenerates enabled translated segments when the engine changed instead of only assembling old audio", async () => {
  const initial = fixtureEditorState();
  initial.dependencies.voice_track = { engine_changed: true, state: "stale", artifact_id: "old-engine-track" };
  const { store } = storeFor(initial);
  await store.getState().load();
  const api = createMockApi();
  const pending = api.defer("POST", "/sources/src-1/voice");
  render(<ApproximationNotice store={store} api={api} projectId="proj-1" sourceId="src-1" />);
  expect(screen.getByText("Voice cần gen lại")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Regenerate voice" }));
  await waitFor(() => expect(api.calls).toHaveLength(1));
  const ids = initial.segments.filter((s) => s.voice_enabled && s.translated_text?.trim()).map((s) => s.id);
  expect(ids.length).toBeGreaterThan(0);
  expect(api.calls[0]).toMatchObject({ body: { expected_editor_revision: initial.editor_revision, segment_ids: ids, acknowledge_possible_charge: false } });
  pending.resolve({ job_id: "regenerate-job", segment_ids: ids });
  await waitFor(() => expect(screen.getByRole("button", { name: "Regenerate voice" })).toBeDisabled());
  act(() => { useSyncStore.getState().applyJobSnapshot(fx.jobView({ id: "regenerate-job", kind: "tts", revision: 2, state: "completed" })); });
  await waitFor(() => expect(screen.getByRole("button", { name: "Regenerate voice" })).toBeEnabled());
  store.getState().dispose();
});

function storeFor(overrides: Parameters<typeof fixtureEditorState>[0] = {}) {
  const state = fixtureEditorState(overrides);
  const persistence: EditorPersistence = {
    load: async () => state,
    loadPreview: async () => fixturePreview(state),
    save: vi.fn(),
    stash: vi.fn(),
    readStash: () => null,
    clearStash: vi.fn(),
    readUnsupportedStash: () => null,
    clearUnsupportedStash: vi.fn(),
  };
  const store = createEditorStore({ persistence, sourceId: state.source_id });
  return { store, persistence };
}

describe("audio inspector", () => {
  it("disables separated modes without separation and keeps voice/original volumes independent", async () => {
    const { store } = storeFor({
      dependencies: {
        ...fixtureEditorState().dependencies,
        separation: "missing",
      },
    });
    await store.getState().load();
    render(<AudioInspector store={store} />);
    expect(
      screen.getByRole("option", { name: "Background only" }),
    ).toBeDisabled();
    fireEvent.change(screen.getByRole("slider", { name: "Original volume" }), {
      target: { value: "0.4" },
    });
    expect(
      store.getState().history?.present.render_spec.audio.original_volume,
    ).toBe(0.4);
    expect(
      store.getState().history?.present.render_spec.audio.voice_volume,
    ).toBe(1);
    store.getState().dispose();
  });
  it("reveals vocals volume only for background plus vocals when separation is ready", async () => {
    const user = userEvent.setup();
    const { store } = storeFor({
      dependencies: {
        ...fixtureEditorState().dependencies,
        separation: "ready",
      },
    });
    await store.getState().load();
    render(<AudioInspector store={store} />);
    await user.selectOptions(
      screen.getByLabelText("Music mode"),
      "background_plus_vocals",
    );
    expect(screen.getByRole("slider", { name: "Vocals volume" })).toBeVisible();
  });
});
