import { createContext, useContext, type RefObject } from "react";
import { useStore, type StoreApi } from "zustand";
import type { ApiLike } from "@/lib/api/api-like";
import type { StudioPanel } from "@/app/paths";
import type { EditorStoreState } from "@/features/editor/store";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import type { StudioState } from "./studio-store";

/** Everything a studio part needs: the two stores, the player handle and the open panel. */
export interface StudioContextValue {
  api: ApiLike;
  projectId: string;
  sourceId: string;
  studio: StoreApi<StudioState>;
  editor: StoreApi<EditorStoreState>;
  player: RefObject<VideoCanvasHandle | null>;
  panel: StudioPanel;
  setPanel(p: StudioPanel): void;
}

const StudioContext = createContext<StudioContextValue | null>(null);
export const StudioProvider = StudioContext.Provider;

export function useStudioContext(): StudioContextValue {
  const value = useContext(StudioContext);
  if (!value) throw new Error("useStudioContext must be used inside the studio");
  return value;
}

/** A slice of the studio store; re-renders when it changes. */
export function useStudio<T>(sel: (s: StudioState) => T): T {
  return useStore(useStudioContext().studio, sel);
}

/** A slice of the editor store; re-renders when it changes. */
export function useEditorState<T>(sel: (s: EditorStoreState) => T): T {
  return useStore(useStudioContext().editor, sel);
}
