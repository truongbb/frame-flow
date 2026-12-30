import { useEffect, useRef } from "react";
import { STUDIO_PANELS } from "@/app/paths";
import { selectReviewState } from "./use-review-state";
import { deleteSegment } from "@/features/editor/model";
import { selectCanSave } from "./studio-store";
import type { StudioContextValue } from "./StudioContext";

/** Targets where a key is typed, not a command: digits there are text, never a panel switch. */
const TEXT_ENTRY = "input, textarea, select, [contenteditable]:not([contenteditable='false'])";
/** Targets with their own Space behaviour. */
const INTERACTIVE = ["INPUT", "TEXTAREA", "SELECT", "BUTTON", "SUMMARY", "A"];

/**
 * The studio's keyboard map: 1–6 open the panels in rail order, and the editor's keys:
 * Cmd/Ctrl+S saves everything, Cmd/Ctrl+Z undoes, Shift+Cmd/Ctrl+Z and Cmd/Ctrl+Y redo, Space plays or pauses,
 * and Delete in the subtitle list removes the selected line. While the AI holds the video, only the panel keys work.
 * An open dialog keeps its keys to itself.
 */
export function useStudioShortcuts(ctx: Pick<StudioContextValue, "studio" | "editor" | "player" | "panel" | "setPanel">, locked: boolean): void {
  const latest = useRef({ ...ctx, locked });
  useEffect(() => { latest.current = { ...ctx, locked }; });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const { studio, editor, player, panel, setPanel, locked } = latest.current;
      const target = e.target instanceof Element ? e.target : null;
      if (target?.closest('[role="dialog"], [role="alertdialog"]')) return;
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();
      const index = /^[1-7]$/.test(e.key) ? Number(e.key) - 1 : -1;
      if (index >= 0) {
        if (mod || e.altKey || e.shiftKey || target?.closest(TEXT_ENTRY)) return;
        e.preventDefault();
        const next = STUDIO_PANELS[index];
        if (next !== "review" || selectReviewState(studio.getState()) !== "none") setPanel(next);
        return;
      }
      if (locked) return;
      const s = studio.getState();
      // Like the top bar: no edits while a save or a run action (start, mode, engine) is in progress.
      const busy = s.saving || s.busy || editor.getState().saving;
      if (mod && key === "s") {
        e.preventDefault();
        if (selectCanSave(s, editor.getState()) && !s.busy) void s.saveAll();
      } else if (mod && key === "z") {
        e.preventDefault();
        if (busy) return;
        if (e.shiftKey) editor.getState().redo();
        else editor.getState().undo();
      } else if (mod && key === "y") {
        e.preventDefault();
        if (!busy) editor.getState().redo();
      } else if (e.code === "Space" && panel !== "review" && !INTERACTIVE.includes(target?.tagName ?? "")) {
        e.preventDefault();
        // While drawing, the video is hidden: Space must not start it out of sight.
        if (s.ui.draw === null) player.current?.toggle();
      } else if (e.key === "Delete" && target?.closest('[role="listbox"]')) {
        const id = editor.getState().selection.segmentId;
        if (id && !busy) {
          e.preventDefault();
          editor.getState().apply((d) => deleteSegment(d, id));
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
}
