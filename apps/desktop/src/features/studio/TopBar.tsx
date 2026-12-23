import { useMemo, useSyncExternalStore } from "react";
import { shallow } from "zustand/shallow";
import type { StoreApi } from "zustand";
import { IconButton } from "@/components/app/IconButton";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Toolbar } from "@/components/app/Toolbar";
import { Icons } from "@/components/app/icons";
import { useT, type MessageKey } from "@/i18n";
import type { EditorStoreState } from "@/features/editor/store";
import { sameDraft, setupErrors } from "@/features/sources/video-setup-model";
import { validateExtractionForm } from "@/features/sources/extraction-form";
import { extractionValue, selectCanSave, selectConflict, selectUnsaved, type StudioState } from "./studio-store";
import { useStudioContext } from "./StudioContext";

/** Why Save is disabled, when the reason is not just "nothing to save" or a save/load in progress. */
function saveBlocker(s: StudioState, e: EditorStoreState): MessageKey | null {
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

interface TopBarView { saving: boolean; unsaved: boolean; canSave: boolean; blocker: MessageKey | null; canUndo: boolean; canRedo: boolean }

function topBarView(s: StudioState, e: EditorStoreState): TopBarView {
  const saving = s.saving || e.saving;
  // A run action (start, mode, engine) blocks edits and Save the same way a save does.
  const blocked = saving || s.busy;
  const canSave = selectCanSave(s, e) && !s.busy;
  return {
    saving, unsaved: selectUnsaved(s, e), canSave, blocker: canSave ? null : saveBlocker(s, e),
    canUndo: !!e.history?.past.length && !blocked, canRedo: !!e.history?.future.length && !blocked,
  };
}

/** A subscribe/read pair over both stores. `read` returns the previous view while nothing it shows changed, so the
 *  top bar re-renders only when one of its values does (not on every playhead tick). */
function topBarSource(studio: StoreApi<StudioState>, editor: StoreApi<EditorStoreState>) {
  let last: TopBarView | null = null;
  const subscribe = (cb: () => void) => { const a = studio.subscribe(cb); const b = editor.subscribe(cb); return () => { a(); b(); }; };
  const read = (): TopBarView => {
    const next = topBarView(studio.getState(), editor.getState());
    if (last && shallow(last, next)) return last;
    last = next;
    return next;
  };
  return { subscribe, read };
}

function useTopBarView(): TopBarView {
  const { studio, editor } = useStudioContext();
  const source = useMemo(() => topBarSource(studio, editor), [studio, editor]);
  return useSyncExternalStore(source.subscribe, source.read);
}

/** The studio's own bar: save state, undo/redo/save, the ⋯ menu and the primary action. */
export function TopBar() {
  const t = useT();
  const { studio, editor } = useStudioContext();
  const { saving, unsaved, canSave, blocker, canUndo, canRedo } = useTopBarView();
  return (
    <div className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border bg-surface px-3">
      <span role="status" className="inline-flex min-w-0">
        <StatusBadge tone={saving ? "info" : unsaved ? "warn" : "ok"}>
          {t(saving ? "studio.topbar.saving" : unsaved ? "studio.topbar.unsaved" : "studio.topbar.saved")}
        </StatusBadge>
      </span>
      <Toolbar label={t("studio.topbar.label")}>
        <IconButton icon={Icons.undo} label="studio.topbar.undo" shortcut="Mod+Z"
          disabled={!canUndo} onClick={() => editor.getState().undo()} />
        <IconButton icon={Icons.redo} label="studio.topbar.redo" shortcut="Shift+Mod+Z"
          disabled={!canRedo} onClick={() => editor.getState().redo()} />
        <IconButton icon={Icons.save} label="studio.topbar.save" shortcut="Mod+S" disabled={!canSave}
          disabledReason={blocker ? t(blocker) : null} onClick={() => void studio.getState().saveAll()} />
        {/* The ⋯ menu and the primary action arrive with the top-bar actions. */}
        <IconButton icon={Icons.more} label="studio.topbar.more" disabled />
        <div data-slot="primary-action" />
      </Toolbar>
    </div>
  );
}
