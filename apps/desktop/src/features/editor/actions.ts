import type { ApiLike } from "@/lib/api/api-like";
import type { components } from "@/lib/api/schema";
import type { EditorStoreState } from "./store";
import type { StoreApi } from "zustand/vanilla";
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
