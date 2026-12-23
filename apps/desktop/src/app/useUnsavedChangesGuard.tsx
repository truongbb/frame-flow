import { useEffect, useRef, useState, type ReactNode } from "react";
import { useBlocker } from "react-router";
import { useNative } from "@/app/providers";
import { ConfirmLeaveDialog } from "@/components/app/ConfirmLeaveDialog";

export interface UnsavedChangesGuardOptions {
  dirty: boolean;
  save(): Promise<void>;
  discard(): void;
}

/** Thrown by `save()` when leaving must wait for the user. The dialog stays open (same intent) and shows `message`. */
export class LeaveBlockedError extends Error { override name = "LeaveBlockedError"; }

/**
 * Guards unsaved drafts against leaving the page (a pathname change; search/hash-only changes such
 * as `?panel=` never block) and against closing the window. Render the returned `dialog`.
 *
 * Window close: clean → the close goes through (Tauri's wrapper destroys the window). Dirty → the
 * close is prevented and the dialog asks; "close" choices end with `native.destroyWindow()`, which
 * does not emit another close-requested event, so no re-entry guard is needed.
 * If `save()` rejects, the dialog closes and the user stays (the page shows its own error). If it
 * rejects with a `LeaveBlockedError`, the dialog stays open and shows that error's message.
 * A close requested while a save is running is held and carried out once that save succeeds.
 * A close requested while the leave dialog is open takes precedence: Save/Discard then close the
 * window instead of navigating.
 *
 * Mount at most one guard at a time: Tauri destroys the window when any close listener does not
 * prevent the close, so a second, clean guard would close the window under a dirty one.
 */
export function useUnsavedChangesGuard({ dirty, save, discard }: UnsavedChangesGuardOptions): { dialog: ReactNode } {
  const native = useNative();
  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname);
  const [closeAsked, setCloseAsked] = useState(false);
  // Which wording the dialog last opened with; kept after it closes so the text does not flip during the exit animation.
  const [lastIntent, setLastIntent] = useState<"leave" | "close">("leave");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const savingRef = useRef(false);
  const closeQueuedRef = useRef(false);
  const dirtyRef = useRef(dirty);
  useEffect(() => { dirtyRef.current = dirty; }, [dirty]);

  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    void native.onCloseRequested((event) => {
      if (savingRef.current) { event.preventDefault(); closeQueuedRef.current = true; return; }
      if (!dirtyRef.current) return;
      event.preventDefault();
      setCloseAsked(true);
      setLastIntent("close");
    }).then((off) => {
      if (disposed) off();
      else unlisten = off;
    });
    return () => { disposed = true; unlisten?.(); };
  }, [native]);

  const leaving = blocker.state === "blocked";
  const open = leaving || closeAsked;
  // A close request wins over a pending navigation: the window is going away either way.
  const intent = closeAsked ? "close" : leaving ? "leave" : lastIntent;

  const finish = async () => {
    setError(null);
    if (closeAsked) {
      setCloseAsked(false);
      if (leaving) blocker.reset?.();
      await native.destroyWindow();
      return;
    }
    if (leaving) { setLastIntent("leave"); blocker.proceed?.(); }
  };
  const stay = () => {
    setError(null);
    if (leaving) { setLastIntent("leave"); blocker.reset?.(); }
    setCloseAsked(false);
  };
  const onSaveAndLeave = async () => {
    setSaving(true);
    setError(null);
    savingRef.current = true;
    closeQueuedRef.current = false;
    try {
      await save();
    } catch (e) {
      const closeQueued = closeQueuedRef.current;
      savingRef.current = false;
      closeQueuedRef.current = false;
      setSaving(false);
      if (e instanceof LeaveBlockedError) {
        setError(e.message);
        // A close requested during the save now needs the user's answer too: ask it in the same dialog.
        if (closeQueued) { setCloseAsked(true); setLastIntent("close"); }
        return;
      }
      stay();
      return;
    }
    savingRef.current = false;
    setSaving(false);
    // A close requested during the save (held by the listener) is carried out after it, unless
    // finish() already destroys the window for a close asked before the save.
    const closeAfter = closeQueuedRef.current && !closeAsked;
    closeQueuedRef.current = false;
    await finish();
    if (closeAfter) await native.destroyWindow();
  };
  const onDiscard = () => { discard(); void finish(); };

  const dialog = (
    <ConfirmLeaveDialog
      open={open}
      saving={saving}
      intent={intent}
      error={error}
      onSaveAndLeave={() => { void onSaveAndLeave(); }}
      onDiscard={onDiscard}
      onStay={stay}
    />
  );
  return { dialog };
}
