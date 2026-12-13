import { createStore, type StoreApi } from "zustand/vanilla";
import { ApiError } from "@/lib/api/errors";
import type { EditorState, PreviewManifest, JobEvent } from "@/lib/api/types";
import {
  draftFromState,
  isDirty,
  validateDraft,
  type EditorDraft,
} from "./model";
import { createHistory, record, undo, redo, type History } from "./history";
import type { EditorPersistence, SaveOutcome } from "./project-persistence";
export class EditorConflictError extends Error {
  constructor(public currentRevision: number) {
    super("The source changed. Keep or export your draft before reloading.");
  }
}
export interface EditorStoreState {
  status: "loading" | "ready" | "error";
  error: ApiError | null;
  history: History<EditorDraft> | null;
  saving: boolean;
  derivedResources: { editor: EditorState; preview: PreviewManifest } | null;
  unsupportedStash: string | null;
  fieldErrors: Record<string, string[]>;
  conflict: { currentRevision: number } | null;
  serverAhead: boolean;
  restoredFromStash: boolean;
  selection: { segmentId: string | null; overlayId: string | null };
  load(): Promise<void>;
  apply(fn: (d: EditorDraft) => EditorDraft, key?: string): void;
  undo(): void;
  redo(): void;
  save(): Promise<SaveOutcome | null>;
  ensureSaved(): Promise<{
    editorRevision: number;
    idMap: Record<string, string>;
  }>;
  reloadDiscardingDraft(): Promise<void>;
  copyDraftText(): string;
  onJobEvent(e: JobEvent): void;
  select(sel: Partial<EditorStoreState["selection"]>): void;
  dispose(): void;
}
export function createEditorStore({
  persistence: p,
  sourceId,
  now = Date.now,
  stashDelayMs = 500,
}: {
  persistence: EditorPersistence;
  sourceId: string;
  now?: () => number;
  stashDelayMs?: number;
}): StoreApi<EditorStoreState> {
  let epoch = 0;
  let stashTimer: ReturnType<typeof setTimeout> | null = null;
  let inFlight: Promise<SaveOutcome | null> | null = null;
  let refreshTimer: ReturnType<typeof setTimeout> | null = null;
  let deferred = false;
  const store = createStore<EditorStoreState>((set, get) => {
    const stash = () => {
      if (stashTimer) clearTimeout(stashTimer);
      const d = get().history?.present;
      if (d && isDirty(d)) p.stash(d);
    };
    const schedule = () => {
      if (stashTimer) clearTimeout(stashTimer);
      stashTimer = setTimeout(stash, stashDelayMs);
    };
    const refresh = async () => {
      const n = ++epoch;
      try {
        const [editor, preview] = await Promise.all([
          p.load(),
          p.loadPreview(),
        ]);
        if (n !== epoch) return;
        if (get().saving) {
          deferred = true;
          return;
        }
        const h = get().history;
        const previous = get().derivedResources;
        if (
          previous &&
          editor.editor_revision < previous.editor.editor_revision
        )
          return;
        const compatible =
          preview.editor_revision === editor.editor_revision &&
          preview.active_extraction_id === editor.active_extraction_id;
        const safePreview = compatible
          ? preview
          : ({
              ...preview,
              voice_track: { state: "stale" as const, artifact_id: null },
              dependencies: {
                ...preview.dependencies,
                voice_track: { state: "stale" as const, artifact_id: null },
              },
            } as PreviewManifest);
        set({ derivedResources: { editor, preview: safePreview } });
        if (!h) return;
        if (editor.editor_revision > h.present.expected_editor_revision) {
          if (isDirty(h.present)) set({ serverAhead: true });
          else set({ history: createHistory(draftFromState(editor)) });
        }
      } catch (e) {
        set({
          error:
            e instanceof ApiError
              ? e
              : new ApiError(String(e), { status: 0, code: "INTERNAL_ERROR" }),
        });
      }
    };
    return {
      status: "loading",
      error: null,
      history: null,
      saving: false,
      derivedResources: null,
      unsupportedStash: null,
      fieldErrors: {},
      conflict: null,
      serverAhead: false,
      restoredFromStash: false,
      selection: { segmentId: null, overlayId: null },
      async load() {
        const n = ++epoch;
        set({ status: "loading" });
        try {
          const [editor, preview] = await Promise.all([
            p.load(),
            p.loadPreview(),
          ]);
          if (n !== epoch) return;
          const stashed = p.readStash();
          const unsupported = p.readUnsupportedStash();
          const restored =
            stashed?.source_id === sourceId &&
            stashed.project_id === editor.project_id
              ? stashed
              : null;
          const conflict =
            restored &&
            (restored.expected_editor_revision !== editor.editor_revision ||
              restored.expected_active_extraction_id !==
                editor.active_extraction_id)
              ? { currentRevision: editor.editor_revision }
              : null;
          set({
            status: "ready",
            history: createHistory(restored ?? draftFromState(editor)),
            derivedResources: { editor, preview },
            unsupportedStash: unsupported,
            conflict,
            restoredFromStash: !!restored,
            selection: {
              segmentId: (restored?.segments ?? editor.segments)[0]?.id ?? null,
              overlayId: null,
            },
          });
        } catch (e) {
          if (n === epoch)
            set({
              status: "error",
              error:
                e instanceof ApiError
                  ? e
                  : new ApiError(String(e), {
                      status: 0,
                      code: "INTERNAL_ERROR",
                    }),
            });
        }
      },
      apply(fn, key) {
        const s = get();
        if (s.saving || !s.history || s.unsupportedStash) return;
        const next = fn(s.history.present);
        set({
          history: record(s.history, next, { coalesceKey: key, now: now() }),
          fieldErrors: {},
        });
        schedule();
      },
      undo() {
        const s = get();
        if (s.saving || !s.history || s.unsupportedStash) return;
        set({ history: undo(s.history) });
        schedule();
      },
      redo() {
        const s = get();
        if (s.saving || !s.history || s.unsupportedStash) return;
        set({ history: redo(s.history) });
        schedule();
      },
      save() {
        if (inFlight) return inFlight;
        const s = get();
        const d = s.history?.present;
        if (!d) return Promise.resolve(null);
        if (s.conflict || s.unsupportedStash)
          return Promise.reject(
            new EditorConflictError(
              s.conflict?.currentRevision ?? d.expected_editor_revision,
            ),
          );
        if (!isDirty(d)) return Promise.resolve(null);
        const errors = validateDraft(d);
        if (Object.keys(errors).length) {
          set({ fieldErrors: errors });
          return Promise.resolve({ kind: "invalid", fieldErrors: errors });
        }
        set({ saving: true });
        stash();
        inFlight = p
          .save(d)
          .then((out) => {
            if (out.kind === "saved") {
              if (stashTimer) clearTimeout(stashTimer);
              p.clearStash();
              set({
                history: createHistory(draftFromState(out.state)),
                conflict: null,
                fieldErrors: {},
                serverAhead: false,
                selection: {
                  ...get().selection,
                  segmentId: get().selection.segmentId
                    ? (out.idMap[get().selection.segmentId!] ??
                      get().selection.segmentId)
                    : null,
                },
              });
            } else if (out.kind === "conflict") {
              set({ conflict: { currentRevision: out.currentRevision } });
              p.stash(d);
            } else set({ fieldErrors: out.fieldErrors });
            return out;
          })
          .finally(() => {
            inFlight = null;
            set({ saving: false });
            if (deferred) {
              deferred = false;
              void refresh();
            }
          });
        return inFlight;
      },
      async ensureSaved() {
        const s = get();
        if (s.conflict || s.unsupportedStash)
          throw new EditorConflictError(s.conflict?.currentRevision ?? 0);
        const r = await get().save();
        if (r?.kind === "conflict")
          throw new EditorConflictError(r.currentRevision);
        if (r?.kind === "invalid")
          throw new Error("The draft has invalid fields");
        return r?.kind === "saved"
          ? { editorRevision: r.state.editor_revision, idMap: r.idMap }
          : {
              editorRevision: get().history!.present.expected_editor_revision,
              idMap: {},
            };
      },
      async reloadDiscardingDraft() {
        if (get().saving) return;
        if (stashTimer) clearTimeout(stashTimer);
        p.clearStash();
        p.clearUnsupportedStash();
        set({ conflict: null, serverAhead: false, unsupportedStash: null });
        await get().load();
      },
      copyDraftText() {
        return (
          get()
            .history?.present.segments.map(
              (s, i) =>
                `#${i + 1} [${s.start_ms}–${s.end_ms}] ${s.source_text} / ${s.translated_text ?? ""}`,
            )
            .join("\n") ??
          get().unsupportedStash ??
          ""
        );
      },
      onJobEvent(e) {
        if (
          e.source_video_id !== sourceId ||
          !["completed", "failed", "cancelled", "waiting_review"].includes(
            e.state,
          )
        )
          return;
        if (get().saving) {
          deferred = true;
          return;
        }
        if (refreshTimer) clearTimeout(refreshTimer);
        refreshTimer = setTimeout(() => void refresh(), 50);
      },
      select(sel) {
        set({ selection: { ...get().selection, ...sel } });
      },
      dispose() {
        epoch++;
        if (stashTimer) clearTimeout(stashTimer);
        if (refreshTimer) clearTimeout(refreshTimer);
        stash();
      },
    };
  });
  return store;
}
