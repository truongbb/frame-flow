import { useMemo, useSyncExternalStore } from "react";
import { shallow } from "zustand/shallow";
import type { StoreApi } from "zustand";
import { IconButton } from "@/components/app/IconButton";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Toolbar } from "@/components/app/Toolbar";
import { Icons } from "@/components/app/icons";
import { useT, type MessageKey } from "@/i18n";
import type { EditorStoreState } from "@/features/editor/store";
import { ExportMenu } from "./ExportMenu";
import { ModeSelect } from "./ModeSelect";
import { MoreMenu } from "./MoreMenu";
import { PresetChip } from "./PresetChip";
import { PrimaryActionButton, RetryAction } from "./PrimaryActionButton";
import { selectCanSave, selectUnsaved, type StudioState } from "./studio-store";
import { useStudioContext } from "./StudioContext";
import { saveBlocker } from "./top-bar-state";
import { usePrimaryAction } from "./use-primary-action";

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

/** The studio's own bar: the processing mode; then save state, undo/redo/save, the ⋯ and Export menus and the primary action. */
export function TopBar() {
  const t = useT();
  const { studio, editor } = useStudioContext();
  const { saving, unsaved, canSave, blocker, canUndo, canRedo } = useTopBarView();
  const { action, behind, retry } = usePrimaryAction();
  return (
    <div className="flex min-h-12 shrink-0 items-center justify-between gap-3 border-b border-border bg-surface px-3 py-1">
      <div className="flex min-w-0 items-center gap-2">
        <ModeSelect />
        <PresetChip />
      </div>
      <div className="flex min-w-0 items-center gap-3">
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
        {/* Save is the primary button while there is something to save. The icon is only for what leaves another
            primary action in place: a changed AI note, and extraction settings that were never saved. */}
        {(unsaved || canSave || blocker) && action.kind !== "save" && action.kind !== "resolveConflict" && <IconButton icon={Icons.save} label="studio.topbar.save" shortcut="Mod+S" disabled={!canSave}
          disabledReason={blocker ? t(blocker) : null} onClick={() => void studio.getState().saveAll()} />}
        <MoreMenu />
        <ExportMenu />
        {behind && <PrimaryActionButton action={behind} secondary />}
        {retry && <RetryAction {...retry} />}
        <PrimaryActionButton action={action} />
      </Toolbar>
      </div>
    </div>
  );
}
