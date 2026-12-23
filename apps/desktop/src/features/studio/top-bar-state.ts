import type { MessageKey } from "@/i18n";
import type { EditorStoreState } from "@/features/editor/store";
import { sameDraft, setupErrors } from "@/features/sources/video-setup-model";
import { validateExtractionForm } from "@/features/sources/extraction-form";
import { extractionValue, selectCanSave, selectConflict, selectUnsaved, type StudioState } from "./studio-store";

/** Why Save is disabled, when the reason is not just "nothing to save" or a save/load in progress. */
export function saveBlocker(s: StudioState, e: EditorStoreState): MessageKey | null {
  if (s.status !== "ready" || s.saving || e.saving || s.busy || selectCanSave(s, e)) return null;
  if (selectConflict(s, e)) return "studio.save.conflict";
  if (!selectUnsaved(s, e) && s.extraction.savedRevision !== null) return null;
  const { draft, baseline } = s.setup;
  const mode = s.extraction.form?.mode;
  if (draft && !sameDraft(draft, baseline)) {
    const first = setupErrors({ ...draft, extraction_mode: mode ?? draft.extraction_mode })[0];
    if (first) return first;
  }
  const form = s.extraction.form;
  if (!form) return null;
  return Object.values(validateExtractionForm(extractionValue(form, s.spec().subtitle_box ?? null), s.models)).flat()[0] ?? null;
}
