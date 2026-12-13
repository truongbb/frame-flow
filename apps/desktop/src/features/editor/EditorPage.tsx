import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiLike } from "@/lib/api/api-like";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import {
  useEditorEvents,
  type EditorEventSource,
} from "@/features/jobs/sync-context";
import { createEditorPersistence } from "./project-persistence";
import { createEditorStore } from "./store";
import { deleteSegment, isDirty, upsertMask, upsertWatermark } from "./model";
import { VideoCanvas, type VideoCanvasHandle } from "./preview/VideoCanvas";
import type { StageMode } from "./preview/geometry";
import { useDraftAss } from "./preview/useDraftAss";
import { SubtitleTimeline } from "./SubtitleTimeline";
import { SubtitleInspector } from "./SubtitleInspector";
import { OverlayInspector } from "./OverlayInspector";
import { AudioInspector } from "./AudioInspector";
import { ApproximationNotice } from "./ApproximationNotice";

export function EditorRoute() {
  const { projectId = "", sourceId = "" } = useParams();
  const api = useApi();
  const generation = useGeneration();
  const events = useEditorEvents();
  return (
    <EditorPage
      key={`${generation}:${projectId}:${sourceId}`}
      api={api}
      projectId={projectId}
      sourceId={sourceId}
      events={events}
    />
  );
}
export function EditorPage({
  api,
  projectId,
  sourceId,
  events,
}: {
  api: ApiLike;
  projectId: string;
  sourceId: string;
  events: EditorEventSource;
}) {
  const store = useMemo(
    () =>
      createEditorStore({
        persistence: createEditorPersistence(api, projectId, sourceId),
        sourceId,
      }),
    [api, projectId, sourceId],
  );
  const [state, setState] = useState(store.getState());
  const [tab, setTab] = useState<"subtitles" | "overlays" | "audio">(
    "subtitles",
  );
  const [currentMs, setCurrentMs] = useState(0);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [follow, setFollow] = useState(false);
  const [mode, setMode] = useState<StageMode>("output");
  const [renderedArtifactId, setRenderedArtifactId] = useState<string | null>(
    null,
  );
  const player = useRef<VideoCanvasHandle>(null);
  useEffect(() => {
    const off = store.subscribe(setState);
    void store.getState().load();
    const eventsOff = events.subscribe((e) => store.getState().onJobEvent(e));
    return () => {
      off();
      eventsOff();
      store.getState().dispose();
    };
  }, [store, events]);
  const draft = state.history?.present ?? null;
  const preview = state.derivedResources?.preview;
  const ass = useDraftAss(api, projectId, sourceId, draft, {
    ass: preview?.subtitle_ass ?? null,
    geometry: preview?.geometry ?? null,
  });
  const save = () =>
    void store
      .getState()
      .save()
      .catch((e) =>
        setSaveError(e instanceof Error ? e.message : "Save failed"),
      );
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const tag = (e.target as HTMLElement)?.tagName;
      const input = ["INPUT", "TEXTAREA", "SELECT"].includes(tag);
      if (mod && e.key.toLowerCase() === "s") {
        e.preventDefault();
        save();
      } else if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) store.getState().redo();
        else store.getState().undo();
      } else if (mod && e.key.toLowerCase() === "y") {
        e.preventDefault();
        store.getState().redo();
      } else if (e.code === "Space" && !input) {
        e.preventDefault();
        player.current?.toggle();
      } else if (
        e.key === "Delete" &&
        (e.target as HTMLElement)?.closest('[role="listbox"]')
      ) {
        const id = store.getState().selection.segmentId;
        if (id) {
          e.preventDefault();
          store.getState().apply((d) => deleteSegment(d, id));
        }
      }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });
  if (state.status === "loading") return <p role="status">Loading editor…</p>;
  if (state.status === "error" || !draft || !preview)
    return (
      <ErrorBanner
        error={state.error}
        onRetry={() => void store.getState().load()}
      />
    );
  return (
    <div className="editor-page">
      <div
        role="toolbar"
        aria-label="Editor actions"
        className="section-actions"
      >
        <button
          type="button"
          className="button primary"
          disabled={state.saving || !isDirty(draft)}
          onClick={save}
        >
          Save{isDirty(draft) ? " changes" : ""}
        </button>
        <button
          type="button"
          className="button secondary"
          disabled={!state.history?.past.length || state.saving}
          onClick={() => store.getState().undo()}
        >
          Undo
        </button>
        <button
          type="button"
          className="button secondary"
          disabled={!state.history?.future.length || state.saving}
          onClick={() => store.getState().redo()}
        >
          Redo
        </button>
        <span className="chip">{isDirty(draft) ? "Unsaved" : "Saved"}</span>
      </div>
      {state.serverAhead && (
        <p role="status">
          This source changed in the background. Your edits are kept.
        </p>
      )}
      {saveError && (
        <p role="alert" className="field-error">
          {saveError}
        </p>
      )}
      {Object.entries(state.fieldErrors).map(([field, errors]) => (
        <p className="field-error" role="alert" key={field}>
          {field}: {errors.join("; ")}
        </p>
      ))}
      {state.unsupportedStash && (
        <p role="alert">
          A saved draft could not be restored. Copy your changes before
          discarding it.
        </p>
      )}
      {state.conflict && (
        <div role="dialog" aria-label="Source changed">
          <p>Your edits are kept. The source has a newer revision.</p>
          <button
            type="button"
            onClick={() => {
              if (
                window.confirm(
                  "Discard your changes and reload the latest version?",
                )
              )
                void store.getState().reloadDiscardingDraft();
            }}
          >
            Reload latest (discards my changes)
          </button>
          <button
            type="button"
            onClick={() =>
              void navigator.clipboard.writeText(
                store.getState().copyDraftText(),
              )
            }
          >
            Copy my changes
          </button>
        </div>
      )}
      <section aria-label="Stage">
        <div className="section-actions">
          <button
            type="button"
            className="button secondary"
            onClick={() => player.current?.toggle()}
          >
            Play / pause
          </button>
          <button
            type="button"
            className="button secondary"
            onClick={() => setMode(mode === "output" ? "source" : "output")}
          >
            {mode === "output" ? "Show source frame" : "Show output frame"}
          </button>
          {preview.dependencies.preview_render.artifact_id && (
            <button
              type="button"
              className="button secondary"
              onClick={() =>
                setRenderedArtifactId(
                  renderedArtifactId
                    ? null
                    : (preview.dependencies.preview_render.artifact_id ?? null),
                )
              }
            >
              {renderedArtifactId
                ? "Edit approximation"
                : "Play rendered preview"}
            </button>
          )}
        </div>
        <VideoCanvas
          ref={player}
          projectId={projectId}
          manifest={preview}
          draft={draft}
          ass={renderedArtifactId ? null : ass.ass}
          geometry={ass.geometry ?? preview.geometry}
          mode={mode}
          renderedArtifactId={renderedArtifactId}
          selectedOverlayId={state.selection.overlayId}
          onSelectOverlay={(overlayId) =>
            store.getState().select({ overlayId })
          }
          onMaskChange={(m, key) =>
            store.getState().apply((d) => upsertMask(d, m), key)
          }
          onWatermarkChange={(w, key) =>
            store.getState().apply((d) => upsertWatermark(d, w), key)
          }
          onTime={setCurrentMs}
        />
      </section>
      <ApproximationNotice
        api={api}
        store={store}
        projectId={projectId}
        sourceId={sourceId}
      />
      <SubtitleTimeline
        store={store}
        currentMs={currentMs}
        follow={follow}
        onSeek={(ms) => player.current?.seek(ms)}
      />
      <label>
        <input
          type="checkbox"
          checked={follow}
          onChange={(e) => setFollow(e.target.checked)}
        />
        Follow playhead
      </label>
      <div role="tablist" aria-label="Editor panels">
        {(["subtitles", "overlays", "audio"] as const).map((t) => (
          <button
            role="tab"
            aria-selected={t === tab}
            key={t}
            type="button"
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      {tab === "subtitles" && (
        <SubtitleInspector
          key={state.selection.segmentId}
          store={store}
          api={api}
          projectId={projectId}
          sourceId={sourceId}
          player={player}
          currentMs={currentMs}
        />
      )}{" "}
      {tab === "overlays" && (
        <OverlayInspector
          store={store}
          api={api}
          projectId={projectId}
          onModeChange={setMode}
        />
      )}{" "}
      {tab === "audio" && <AudioInspector store={store} />}
    </div>
  );
}
