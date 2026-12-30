import { createStore, type StoreApi } from "zustand/vanilla";
import { ApiError } from "@/lib/api/errors";
import type { EditorState, PreviewManifest, JobEvent, Watermark } from "@/lib/api/types";
import {
  completeRenderSpec,
  deepEqual,
  draftFromState,
  isDirty,
  rebaseDraft,
  swapSubtitleFontArtifact,
  swapWatermarkArtifacts,
  validateDraft,
  type EditorDraft,
  type LibrarySubtitleFont,
  type RebaseKeep,
} from "./model";
import { translate } from "@/i18n";
import { createHistory, record, undo, redo, type History } from "./history";
import type { EditorPersistence, SaveOutcome } from "./project-persistence";
/**
 * AI layout changes keep the editor revision (raw TTS stays valid), so a dirty draft whose
 * base layout is no longer the server's would pass the save CAS and write the old layout back.
 */
function layoutDiverged(d: EditorDraft, server: EditorState): boolean {
  return isDirty(d) && !deepEqual(completeRenderSpec(server.render_spec), completeRenderSpec(d.base.render_spec));
}
function rebaseLayout(h: History<EditorDraft>, server: EditorState, takeServer: boolean): History<EditorDraft> {
  const move = (d: EditorDraft): EditorDraft => ({
    ...d,
    base: { ...d.base, render_spec: server.render_spec, render_spec_revision: server.render_spec_revision },
    render_spec: takeServer ? completeRenderSpec(server.render_spec) : d.render_spec,
    // Fields a library style set belong to the layout that was dropped.
    library_style_fields: takeServer ? [] : d.library_style_fields,
  });
  return { ...h, past: h.past.map(move), present: move(h.present), future: h.future.map(move) };
}
export class EditorConflictError extends Error {
  constructor(public currentRevision: number) {
    super(translate("studio.save.conflict"));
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
  /** The server layout changed under a dirty draft at the same revision (AI layout edit). */
  layoutConflict: { server: EditorState } | null;
  serverAhead: boolean;
  restoredFromStash: boolean;
  selection: { segmentId: string | null; overlayId: string | null };
  /** Set by an outer save sequence (the studio's Save): user edits, undo and redo wait until it ends. */
  locked: boolean;
  setLocked(locked: boolean): void;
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
  /** Resolve a layout conflict: keep the draft's layout, or take the server's (edits kept). */
  resolveLayoutConflict(choice: "keep_mine" | "take_server"): void;
  /** Move the draft and its undo history onto a newer server revision of the same active extraction. */
  rebaseOnto(server: EditorState, keep: RebaseKeep): "rebased" | "conflict";
  /** Repair history entries that still refer to the missing artifact, without adding an undo step. */
  swapWatermarkArtifacts(expected: Watermark, artifacts: Parameters<typeof swapWatermarkArtifacts>[2]): boolean;
  swapSubtitleFontArtifact(expected: LibrarySubtitleFont, fontId: string): boolean;
  /** Flag a revision conflict and stash the current draft so it survives a reload. */
  markConflict(currentRevision: number): void;
  /** Drop the draft for good: clear both stashes and restart from the loaded server state. */
  discardDraft(): void;
  copyDraftText(): string;
  refreshResources(): void;
  onJobEvent(e: Pick<JobEvent, "source_video_id" | "state">): void;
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
      else if (d) p.clearStash();
    };
    const schedule = () => {
      if (stashTimer) clearTimeout(stashTimer);
      stashTimer = setTimeout(stash, stashDelayMs);
    };
    const repairHistory = (repair: (draft: EditorDraft) => EditorDraft): boolean => {
      const h = get().history;
      if (!h) return false;
      const past = h.past.map(repair);
      const present = repair(h.present);
      const future = h.future.map(repair);
      if (present === h.present && past.every((d, i) => d === h.past[i]) && future.every((d, i) => d === h.future[i])) return false;
      set({ history: { ...h, past, present, future } });
      schedule();
      return true;
    };
    const refresh = async () => {
      // A terminal job snapshot can arrive before the initial editor load.
      // Refresh must not invalidate that load before it creates the draft.
      if (get().status === "loading") { deferred = true; return; }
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
        } else if (editor.editor_revision === h.present.expected_editor_revision && layoutDiverged(h.present, editor)) {
          set({ layoutConflict: { server: editor } });
        } else if (editor.editor_revision === h.present.expected_editor_revision && !isDirty(h.present)) {
          // Jobs can update translations, review and voice resources without a
          // manual editor revision. Refresh the clean draft as well as preview.
          set({ history: createHistory(draftFromState(editor)) });
        }
      } catch (e) {
        if (n !== epoch) return;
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
      layoutConflict: null,
      serverAhead: false,
      restoredFromStash: false,
      selection: { segmentId: null, overlayId: null },
      locked: false,
      setLocked(locked) { set({ locked }); },
      async load() {
        const n = ++epoch;
        set({ status: "loading", error: null });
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
          const draft = restored ?? draftFromState(editor);
          set({
            status: "ready",
            history: createHistory(draft),
            derivedResources: { editor, preview },
            unsupportedStash: unsupported,
            conflict,
            layoutConflict: !conflict && layoutDiverged(draft, editor) ? { server: editor } : null,
            restoredFromStash: !!restored,
            selection: {
              segmentId: (restored?.segments ?? editor.segments)[0]?.id ?? null,
              overlayId: null,
            },
          });
          if (deferred) { deferred = false; void refresh(); }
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
        if (s.saving || s.locked || !s.history || s.unsupportedStash) return;
        const next = fn(s.history.present);
        set({
          history: record(s.history, next, { coalesceKey: key, now: now() }),
          fieldErrors: {},
        });
        schedule();
      },
      undo() {
        const s = get();
        if (s.saving || s.locked || !s.history || s.unsupportedStash) return;
        set({ history: undo(s.history) });
        schedule();
      },
      redo() {
        const s = get();
        if (s.saving || s.locked || !s.history || s.unsupportedStash) return;
        set({ history: redo(s.history) });
        schedule();
      },
      save() {
        if (inFlight) return inFlight;
        const s = get();
        const d = s.history?.present;
        if (!d) return Promise.resolve(null);
        if (s.conflict || s.unsupportedStash || s.layoutConflict)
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
        if (s.conflict || s.unsupportedStash || s.layoutConflict)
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
        set({ conflict: null, layoutConflict: null, serverAhead: false, unsupportedStash: null });
        await get().load();
      },
      resolveLayoutConflict(choice) {
        const s = get();
        if (!s.layoutConflict || !s.history || s.saving || s.locked) return;
        set({
          history: rebaseLayout(s.history, s.layoutConflict.server, choice === "take_server"),
          layoutConflict: null,
        });
        schedule();
      },
      rebaseOnto(server, keep) {
        const s = get();
        if (!s.history || !s.derivedResources) return "conflict";
        if (server.active_extraction_id !== s.history.present.expected_active_extraction_id) {
          get().markConflict(server.editor_revision);
          return "conflict";
        }
        const move = (d: EditorDraft) => rebaseDraft(d, server, keep);
        const h = s.history;
        set({
          history: { ...h, past: h.past.map(move), present: move(h.present), future: h.future.map(move) },
          derivedResources: { ...s.derivedResources, editor: server },
          serverAhead: false,
          layoutConflict: null,
        });
        schedule();
        return "rebased";
      },
      swapWatermarkArtifacts(expected, artifacts) {
        return repairHistory((d) => swapWatermarkArtifacts(d, expected, artifacts));
      },
      swapSubtitleFontArtifact(expected, fontId) {
        return repairHistory((d) => swapSubtitleFontArtifact(d, expected, fontId));
      },
      markConflict(currentRevision) {
        set({ conflict: { currentRevision } });
        const d = get().history?.present;
        if (d) p.stash(d);
      },
      discardDraft() {
        const s = get();
        if (stashTimer) clearTimeout(stashTimer);
        p.clearStash();
        p.clearUnsupportedStash();
        set({
          ...(s.derivedResources ? { history: createHistory(draftFromState(s.derivedResources.editor)) } : {}),
          conflict: null,
          layoutConflict: null,
          serverAhead: false,
          unsupportedStash: null,
          fieldErrors: {},
        });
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
        get().refreshResources();
      },
      refreshResources() {
        if (get().saving || get().status === "loading") {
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
        deferred = false;
        if (stashTimer) clearTimeout(stashTimer);
        if (refreshTimer) clearTimeout(refreshTimer);
        stash();
      },
    };
  });
  return store;
}
