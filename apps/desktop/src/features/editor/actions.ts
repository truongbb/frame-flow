import type { ApiLike } from "@/lib/api/api-like";
import type { components } from "@/lib/api/schema";
import type { EditorStoreState } from "./store";
import type { StoreApi } from "zustand/vanilla";
import { translate } from "@/i18n";
type S = components["schemas"];
async function saved(store: StoreApi<EditorStoreState>) {
  return store.getState().ensureSaved();
}
export async function retranslateWithNewContext(
  api: ApiLike,
  store: StoreApi<EditorStoreState>,
  projectId: string,
  sourceId: string,
  segmentIds: string[],
): Promise<S["LocalizationJobCreated"]> {
  const r = await saved(store);
  const ids = segmentIds.map((i) => r.idMap[i] ?? i);
  return api.post(
    `/sources/${sourceId}/translate`,
    {
      expected_editor_revision: r.editorRevision,
      segment_ids: ids,
      scope: null,
      acknowledge_possible_charge: false,
    },
    { projectId },
  );
}
export async function regenerateVoice(
  api: ApiLike,
  store: StoreApi<EditorStoreState>,
  projectId: string,
  sourceId: string,
  segmentIds: string[],
): Promise<S["LocalizationJobCreated"]> {
  const r = await saved(store);
  const ids = segmentIds.map((i) => r.idMap[i] ?? i);
  return api.post(
    `/sources/${sourceId}/voice`,
    {
      expected_editor_revision: r.editorRevision,
      segment_ids: ids,
      acknowledge_possible_charge: false,
    },
    { projectId },
  );
}

/** Review continuation: save the current Vietsub before generating all enabled voices. */
export async function generateAllVoices(api: ApiLike, store: StoreApi<EditorStoreState>, projectId: string, sourceId: string): Promise<S["LocalizationJobCreated"]> {
  const r = await saved(store);
  // The draft after the save: `derivedResources` still holds the segments from before it.
  const draft = store.getState().history?.present;
  if (!draft) throw new Error(translate("studio.errors.editorNotLoaded"));
  const segmentIds = draft.segments
    .filter((s) => s.voice_enabled && s.translated_text?.trim())
    .map((s) => s.id);
  if (!segmentIds.length) throw new Error(translate("studio.errors.noVoiceSegments"));
  return api.post(`/sources/${sourceId}/voice`, {
    expected_editor_revision: r.editorRevision, segment_ids: segmentIds, acknowledge_possible_charge: false,
  }, { projectId });
}
export async function renderPreview(
  api: ApiLike,
  store: StoreApi<EditorStoreState>,
  projectId: string,
  sourceId: string,
): Promise<S["RenderEnqueueResponse"]> {
  const r = await saved(store);
  return api.post(
    `/sources/${sourceId}/preview-render`,
    { expected_editor_revision: r.editorRevision, voice_artifact_ids: null },
    { projectId },
  );
}

/** Export the complete video directly from the saved editor state. */
export async function exportFullVideo(
  api: ApiLike, store: StoreApi<EditorStoreState>, projectId: string, sourceId: string,
): Promise<S["RenderEnqueueResponse"]> {
  const r = await saved(store);
  return api.post(`/sources/${sourceId}/render`, {
    expected_editor_revision: r.editorRevision, voice_artifact_ids: null,
  }, { projectId });
}

/** Rebuilds the assembled track from existing segment audio after timing/enable edits. */
export async function rebuildVoiceTrack(
  api: ApiLike,
  store: StoreApi<EditorStoreState>,
  projectId: string,
  sourceId: string,
): Promise<S["LocalizationJobCreated"]> {
  const r = await saved(store);
  return api.post(
    `/sources/${sourceId}/voice`,
    { expected_editor_revision: r.editorRevision, segment_ids: [], acknowledge_possible_charge: false },
    { projectId },
  );
}
