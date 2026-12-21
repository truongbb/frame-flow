import { Icon } from "@/lib/ui/Icon";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiLike } from "@/lib/api/api-like";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { ApiError } from "@/lib/api/errors";
import {
  useEditorEvents,
  useJob,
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
import "@/features/sources/workspace-repair.css";
import "./editor-inspectors.css";
import { notify } from "@/lib/ui/notifications";
import { generateAllVoices } from "./actions";
import { JobProgress } from "@/lib/ui/JobProgress";
import { attentionLabel, JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import { getSource } from "@/features/sources/api";
import { AIRunPanel } from "@/features/ai/AIRunPanel";
import { ApprovalPage } from "@/features/ai/ApprovalPage";
import { changeAIRun } from "@/features/ai/ai-api";
import { useResource } from "@/lib/use-resource";

const EDITOR_TABS = ["subtitles", "overlays", "audio", "ai"] as const;

export function EditorRoute() {
  const { projectId = "", sourceId = "" } = useParams();
  const api = useApi();
  const generation = useGeneration();
  const events = useEditorEvents();
  const [params] = useSearchParams();
  if (params.get("view") === "approve")
    return <ApprovalPage key={`${generation}:${projectId}:${sourceId}`} api={api} projectId={projectId} sourceId={sourceId} />;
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
  const [tab, setTab] = useState<(typeof EDITOR_TABS)[number]>(
    "subtitles",
  );
  const [visitedAI, setVisitedAI] = useState(false);
  const refreshResources = useCallback(() => store.getState().refreshResources(), [store]);
  function selectTab(next: (typeof EDITOR_TABS)[number]) {
    if (next === "ai") setVisitedAI(true);
    setTab(next);
  }
  const [currentMs, setCurrentMs] = useState(0);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [startingVoice, setStartingVoice] = useState(false);
  const [voiceJobId, setVoiceJobId] = useState<string | null>(null);
  const source = useResource(() => getSource(api, projectId, sourceId), [api, projectId, sourceId]);
  const locked = source.data?.workflow_status === "ai_running";
  const aiRunId = source.data?.ai_run?.id ?? null;
  const [pausing, setPausing] = useState(false);
  const reloadSource = source.reload;
  useEffect(() => {
    if (!locked) return;
    const timer = setInterval(() => void reloadSource(), 3000);
    return () => clearInterval(timer);
  }, [locked, reloadSource]);
  // AI render-spec changes keep the editor revision (raw TTS stays valid), so a stale draft
  // would pass the save CAS and put the old layout back. Reload when the AI lock clears.
  const wasLocked = useRef(false);
  useEffect(() => {
    if (wasLocked.current && !locked) store.getState().refreshResources();
    wasLocked.current = locked;
  }, [locked, store]);
  // A job event for this video can mean an AI run just started (chain hand-off): re-read the
  // source so the lock engages while the run works.
  const reloadSourceRef = useRef(reloadSource);
  reloadSourceRef.current = reloadSource;
  useEffect(
    () => events.subscribe((e) => { if (e.source_video_id === sourceId) void reloadSourceRef.current(); }),
    [events, sourceId],
  );
  const pauseAI = () => {
    if (!aiRunId || pausing) return;
    setPausing(true);
    setSaveError(null);
    void changeAIRun(api, projectId, aiRunId, "cancel")
      .then(() => Promise.all([reloadSource(), store.getState().refreshResources()]))
      .catch((e) => setSaveError(e instanceof Error ? e.message : "Could not pause the AI run"))
      .finally(() => setPausing(false));
  };
  const resumedVoice = source.data?.jobs
    .filter((j) => j.kind === "tts" && j.state !== "created")
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
  const trackedVoiceId = voiceJobId ?? resumedVoice?.id ?? null;
  const voiceJob = useJob(trackedVoiceId, resumedVoice);
  const voiceState = voiceJob?.state;
  const voiceRunning = !!trackedVoiceId && (!voiceJob || ["created", "queued", "running"].includes(voiceJob.state));
  useEffect(() => {
    if (voiceState && JOB_TERMINAL_OR_REVIEW.has(voiceState)) {
      store.getState().onJobEvent({ source_video_id: sourceId, state: voiceState });
    }
  }, [store, sourceId, trackedVoiceId, voiceState]);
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
      .then((out) => {
        if (out?.kind === "saved") { setSaveError(null); notify("Editor changes saved."); }
        else if (out?.kind === "invalid") notify("Fix the highlighted editor fields before saving.", "warning");
        else if (out?.kind === "conflict") notify("This video changed elsewhere. Review the conflict before saving.", "warning");
      })
      .catch((e) =>
        setSaveError(e instanceof Error ? e.message : "Save failed"),
      );
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (locked) return;
      const mod = e.metaKey || e.ctrlKey;
      const tag = (e.target as HTMLElement)?.tagName;
      const interactive = ["INPUT", "TEXTAREA", "SELECT", "BUTTON", "SUMMARY", "A"].includes(tag);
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
      } else if (e.code === "Space" && !interactive) {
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
    <div className="editor-page text-editor-workspace">
      <div className="editor-workspace-alerts">
      {locked && (
        <div role="status" className="editor-ai-lock">
          <Icon name="alert" size={18} />
          <strong>AI đang chạy</strong>
          <span>Trình chỉnh sửa đang bị khóa để AI không ghi đè thay đổi của bạn.</span>
          <button type="button" className="button secondary" disabled={pausing || !aiRunId} onClick={pauseAI}>Tạm dừng AI để sửa</button>
        </div>
      )}
      {voiceRunning && <JobProgress label={voiceJob?.step || "Voice queued"} progress={voiceJob?.progress} startedAt={voiceJob?.startedAt} />}
      {voiceJob && ["waiting_review", "failed", "cancelled"].includes(voiceJob.state) && (
        <p role="alert" className="field-error">
          {voiceJob.job?.error_code ? attentionLabel(voiceJob.job.error_code) : attentionLabel(voiceJob.state)}
        </p>
      )}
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
      {state.layoutConflict && (
        <div role="dialog" aria-label="Layout changed">
          <p>Bố cục (vùng sub, vùng che, kiểu chữ) đã được đổi ở nơi khác, ví dụ do AI, trong khi bạn còn bản nháp chưa lưu. Chọn bố cục để giữ trước khi lưu; các sửa câu của bạn vẫn được giữ.</p>
          <button type="button" onClick={() => store.getState().resolveLayoutConflict("keep_mine")}>Giữ bố cục của tôi</button>
          <button type="button" onClick={() => store.getState().resolveLayoutConflict("take_server")}>Dùng bố cục mới</button>
        </div>
      )}
      </div>
      <section aria-label="Stage" className="editor-stage">
      <fieldset className="editor-lock" disabled={locked}>
        <div className="section-actions">
          <button type="button" className="button primary" disabled={startingVoice || voiceRunning || state.status !== "ready" || !!state.conflict || !!state.layoutConflict || !draft.segments.some((s) => s.voice_enabled && s.translated_text?.trim())} onClick={() => {
            if (startingVoice || voiceRunning) return;
            setSaveError(null);
            setStartingVoice(true);
            void generateAllVoices(api, store, projectId, sourceId).then((result) => {
              setVoiceJobId(result.job_id); notify("Vietsub saved. Voice generation queued.");
            }).catch((e) => {
              const fields = e instanceof ApiError
                ? Object.entries(e.fieldErrors).map(([field, errors]) => `${field}: ${errors.join("; ")}`)
                : [];
              setSaveError([e instanceof Error ? e.message : "Could not generate voice", ...fields].join(" — "));
            }).finally(() => setStartingVoice(false));
          }}>{startingVoice ? "Starting voice…" : voiceRunning ? "Generating voice…" : "Generate voice"}</button>
          <button
            type="button"
            className="button secondary"
            title="Compare the original frame with the subtitle and overlay changes"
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
        <div className="editor-video-frame"><VideoCanvas
          fillAvailableHeight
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
        /></div>
      <ApproximationNotice
        api={api}
        store={store}
        projectId={projectId}
        sourceId={sourceId}
      />
      </fieldset>
      </section>
      <aside className="editor-side-panel">
      <fieldset className="editor-lock" disabled={locked}>
      <div role="toolbar" aria-label="Editor actions" className="section-actions editor-actionbar editor-actionbar-top">
        <button type="button" className="button primary" disabled={state.saving || !isDirty(draft) || !!state.layoutConflict} onClick={save}>{state.saving ? "Saving…" : isDirty(draft) ? "Save changes" : "Save"}</button>
        <button type="button" className="button secondary" disabled={!state.history?.past.length || state.saving} onClick={() => store.getState().undo()}>Undo</button>
        <button type="button" className="button secondary" disabled={!state.history?.future.length || state.saving} onClick={() => store.getState().redo()}>Redo</button>
        <span className="chip">{isDirty(draft) ? "Unsaved" : "Saved"}</span>
      </div>
      </fieldset>
      <div role="tablist" aria-label="Editor panels" className="editor-tabs">
        {EDITOR_TABS.map((t) => (
          <button
            role="tab"
            aria-selected={t === tab}
            id={`editor-tab-${t}`}
            aria-controls={`editor-panel-${t}`}
            tabIndex={t === tab ? 0 : -1}
            key={t}
            type="button"
            onClick={() => selectTab(t)}
            onKeyDown={(e) => {
              if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
              e.preventDefault(); const direction = e.key === "ArrowRight" ? 1 : -1;
              const next = EDITOR_TABS[(EDITOR_TABS.indexOf(t) + direction + EDITOR_TABS.length) % EDITOR_TABS.length];
              selectTab(next); document.getElementById(`editor-tab-${next}`)?.focus();
            }}
          >
            {{ subtitles: "Subtitles", overlays: "Overlay", audio: "Audio", ai: "AI Workflow" }[t]}
          </button>
        ))}
      </div>
      {tab !== "ai" && <fieldset className="editor-lock" disabled={locked}><div className="editor-tab-content" role="tabpanel" id={`editor-panel-${tab}`} aria-labelledby={`editor-tab-${tab}`}>
      {tab === "subtitles" && (<>
      <SubtitleTimeline
        store={store}
        currentMs={currentMs}
        follow={follow}
        onSeek={(ms) => player.current?.seek(ms)}
      />
      <label className="editor-toggle editor-follow" title="Automatically scroll the subtitle list to keep the currently playing subtitle visible. Your selected subtitle stays unchanged.">
        <input
          type="checkbox"
          checked={follow}
          onChange={(e) => setFollow(e.target.checked)}
        />
        <span>Follow playhead<small>Keep the playing subtitle in view</small></span>
      </label>
        <SubtitleInspector
          key={state.selection.segmentId}
          store={store}
          api={api}
          projectId={projectId}
          sourceId={sourceId}
          player={player}
          currentMs={currentMs}
        />
      </>)}
      {tab === "overlays" && (
        <OverlayInspector
          store={store}
          api={api}
          projectId={projectId}
          sourceId={sourceId}
          onModeChange={setMode}
        />
      )}{" "}
      {tab === "audio" && <AudioInspector store={store} />}
      </div></fieldset>}
      {visitedAI && <div className="editor-tab-content" role="tabpanel" id="editor-panel-ai" aria-labelledby="editor-tab-ai" hidden={tab !== "ai"}>
        <AIRunPanel
          api={api}
          projectId={projectId}
          sourceId={sourceId}
          editorRevision={draft.expected_editor_revision}
          draftBlocked={isDirty(draft) || state.saving || !!state.conflict || !!state.layoutConflict || state.serverAhead || !!state.unsupportedStash}
          draftBlockReason={state.saving ? "Saving editor changes…" :
            state.conflict || state.layoutConflict || state.serverAhead || state.unsupportedStash
              ? "Your editor draft differs from the saved video. Resolve the editor conflict before resuming; your draft is kept."
              : "Subtitle approvals and other editor changes have not been saved yet. Save them here to enable Resume run."}
          onSaveDraft={!state.saving && !state.conflict && !state.layoutConflict && !state.serverAhead && !state.unsupportedStash && isDirty(draft) ? save : undefined}
          onReviewDraft={() => selectTab("subtitles")}
          onListenAudio={() => selectTab("audio")}
          editorState={state.derivedResources?.editor}
          onSourceChange={refreshResources}
        />
      </div>}
      </aside>
    </div>
  );
}
