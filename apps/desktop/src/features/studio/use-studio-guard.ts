import { useCallback, useSyncExternalStore, type ReactNode } from "react";
import type { StoreApi } from "zustand";
import { LeaveBlockedError, useUnsavedChangesGuard } from "@/app/useUnsavedChangesGuard";
import { translate, type MessageKey } from "@/i18n";
import type { EditorStoreState } from "@/features/editor/store";
import { validateExtractionForm } from "@/features/sources/extraction-form";
import { extractionValue, selectConflict, selectUnsaved, type StudioState } from "./studio-store";
import type { StudioContextValue } from "./StudioContext";

const blocked = (key: MessageKey) => new LeaveBlockedError(translate(key));

/** Saves every draft, and rejects unless nothing unsaved is left. A rejection keeps the user in the studio. */
async function saveBeforeLeaving(studio: StoreApi<StudioState>, editor: StoreApi<EditorStoreState>): Promise<void> {
  // Save is disabled during a conflict (selectCanSave): the user picks a side first. Leaving must not go round that.
  if (selectConflict(studio.getState(), editor.getState())) throw blocked("studio.save.conflict");
  const r = await studio.getState().saveAll();
  if (!r.ok) {
    // A run or video action is writing: nothing was saved and there is no failed part to name.
    if ("busy" in r) throw blocked("errors.PROJECT_BUSY");
    throw new Error(r.part); // the banner names the part
  }
  // saveAll() skips an extraction form it cannot send, and still succeeds: say what is wrong with the form.
  const s = studio.getState();
  if (selectUnsaved({ ...s, reference: { file: null, transcript: "", libraryVoiceId: null } }, editor.getState())) {
    const { form } = s.extraction;
    const invalid = form ? Object.values(validateExtractionForm(extractionValue(form, s.spec().subtitle_box ?? null), s.models)).flat()[0] : undefined;
    throw invalid ? blocked(invalid) : new Error("unsaved");
  }
  if (r.referenceWaiting) throw blocked("studio.save.referenceTranscriptRequired");
}

/** Asks before unsaved studio drafts are lost by leaving the page or closing the window. Render the returned `dialog`. */
export function useStudioGuard({ studio, editor }: Pick<StudioContextValue, "studio" | "editor">): { dialog: ReactNode } {
  const subscribe = useCallback((cb: () => void) => {
    const offStudio = studio.subscribe(cb);
    const offEditor = editor.subscribe(cb);
    return () => { offStudio(); offEditor(); };
  }, [studio, editor]);
  const dirty = useSyncExternalStore(subscribe, () => selectUnsaved(studio.getState(), editor.getState()));
  return useUnsavedChangesGuard({
    dirty,
    save: () => saveBeforeLeaving(studio, editor),
    discard: () => studio.getState().discardAll(),
  });
}
