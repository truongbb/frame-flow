import { useCallback, useMemo, useSyncExternalStore } from "react";
import type { StoreApi } from "zustand";
import { deepEqual, type DraftRenderSpec } from "@/features/editor/model";
import type { EditorStoreState } from "@/features/editor/store";
import type { StudioState } from "./studio-store";
import { useStudioContext } from "./StudioContext";

/** A value read from both stores, re-read when either changes. `sel` must return a primitive or a stable reference. */
export function useStudioSelector<T>(sel: (s: StudioState, e: EditorStoreState) => T): T {
  const { studio, editor } = useStudioContext();
  const subscribe = useCallback((cb: () => void) => {
    const a = studio.subscribe(cb);
    const b = editor.subscribe(cb);
    return () => { a(); b(); };
  }, [studio, editor]);
  return useSyncExternalStore(subscribe, () => sel(studio.getState(), editor.getState()));
}

/** Reads `studio.spec()`, returning the previous object while the value is equal. */
function specReader(studio: StoreApi<StudioState>): () => DraftRenderSpec {
  let last: DraftRenderSpec | null = null;
  return () => {
    const next = studio.getState().spec();
    if (last && (last === next || deepEqual(last, next))) return last;
    last = next;
    return next;
  };
}

/** The spec being edited (`studio.spec()`, which reads both stores): re-read when either store changes, and the same
 *  object while its value is equal, so playhead ticks don't re-render its readers. */
export function useStudioSpec(): DraftRenderSpec {
  const { studio } = useStudioContext();
  const read = useMemo(() => specReader(studio), [studio]);
  return useStudioSelector(read);
}
