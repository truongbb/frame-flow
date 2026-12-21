import type { ApiLike } from "@/lib/api/api-like";
import type { EditorDraft } from "./model";
import { migrateDraft, toSaveRequest } from "./model";
import type {
  EditorSaveResponse,
  EditorState,
  PreviewManifest,
} from "@/lib/api/types";
import { isRevisionConflict, isApiError } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";
import { notify } from "@/lib/ui/notifications";

type Schemas = components["schemas"];
export type SaveOutcome =
  | {
      kind: "saved";
      state: Schemas["EditorState"];
      idMap: Record<string, string>;
    }
  | { kind: "conflict"; currentRevision: number }
  | { kind: "invalid"; fieldErrors: Record<string, string[]> };
export const draftStorageKey = (sourceId: string) =>
  `frameflow.editor.draft.${sourceId}`;
const quarantineKey = (sourceId: string) =>
  `${draftStorageKey(sourceId)}.unsupported`;
export interface EditorPersistence {
  loadPreview(): Promise<PreviewManifest>;
  load(): Promise<EditorState>;
  save(d: EditorDraft): Promise<SaveOutcome>;
  stash(d: EditorDraft): void;
  readStash(): EditorDraft | null;
  clearStash(): void;
  readUnsupportedStash(): string | null;
  clearUnsupportedStash(): void;
}
export function createEditorPersistence(
  api: ApiLike,
  projectId: string,
  sourceId: string,
  storage: Storage = localStorage,
): EditorPersistence {
  // Storage can be full or disabled. Draft backup must never throw during route cleanup.
  const read = (key: string) => { try { return storage.getItem(key); } catch { return null; } };
  const write = (key: string, value: string) => {
    try { storage.setItem(key, value); }
    catch { notify("Local draft backup is unavailable. Save your editor changes before leaving this screen.", "warning"); }
  };
  const remove = (key: string) => { try { storage.removeItem(key); } catch { /* A stale backup can be ignored on the next load. */ } };
  return {
    loadPreview: () =>
      api.get<PreviewManifest>(
        `/sources/${encodeURIComponent(sourceId)}/preview`,
        { projectId },
      ),
    load: () =>
      api.get<EditorState>(`/sources/${encodeURIComponent(sourceId)}/editor`, {
        projectId,
      }),
    async save(d) {
      try {
        const out = await api.put<EditorSaveResponse>(
          `/sources/${encodeURIComponent(sourceId)}/editor`,
          toSaveRequest(d),
          { projectId },
        );
        return { kind: "saved", state: out.state, idMap: out.id_map };
      } catch (e) {
        if (isRevisionConflict(e))
          return {
            kind: "conflict",
            currentRevision: Number(
              e.details?.current_revision ?? d.expected_editor_revision,
            ),
          };
        if (isApiError(e, "VALIDATION_FAILED"))
          return { kind: "invalid", fieldErrors: e.fieldErrors };
        throw e;
      }
    },
    stash: (d) => write(draftStorageKey(sourceId), JSON.stringify(d)),
    readStash: () => {
      const raw = read(draftStorageKey(sourceId));
      if (!raw) return null;
      try {
        const d = migrateDraft(JSON.parse(raw));
        if (d) return d;
        write(quarantineKey(sourceId), raw);
        return null;
      } catch {
        write(quarantineKey(sourceId), raw);
        return null;
      }
    },
    clearStash: () => remove(draftStorageKey(sourceId)),
    readUnsupportedStash: () => read(quarantineKey(sourceId)),
    clearUnsupportedStash: () => remove(quarantineKey(sourceId)),
  };
}
