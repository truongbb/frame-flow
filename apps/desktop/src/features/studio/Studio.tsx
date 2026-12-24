import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { useStore, type StoreApi } from "zustand";
import type { ApiLike } from "@/lib/api/api-like";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useT } from "@/i18n";
import { parsePanel, type StudioPanel } from "@/app/paths";
import { useJob, type EditorEventSource } from "@/features/jobs/sync-context";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import { createEditorStore, type EditorStoreState } from "@/features/editor/store";
import type { VideoCanvasHandle } from "@/features/editor/preview/VideoCanvas";
import { createStudioStore, type StudioState } from "./studio-store";
import { StudioProvider, useEditorState, useStudio, useStudioContext, type StudioContextValue } from "./StudioContext";
import { StudioCrumbs } from "./StudioCrumbs";
import { TopBar } from "./TopBar";
import { Rail } from "./Rail";
import { useStudioShortcuts } from "./use-studio-shortcuts";
import { useStudioGuard } from "./use-studio-guard";
import { Stage } from "./Stage";
import { StageStatus } from "./StageStatus";
import { cn } from "@/lib/utils";
import { Timeline } from "./Timeline";
import { LogsPanel } from "./panels/LogsPanel";
import { RegionsPanel } from "./panels/RegionsPanel";
import { ReviewPanel } from "./panels/ReviewPanel";
import { TextStylePanel } from "./panels/TextStylePanel";
import { SubtitlesPanel } from "./panels/SubtitlesPanel";
import { AudioPanel } from "./panels/AudioPanel";
import { AIPanel } from "./panels/AIPanel";
import { StudioBanners } from "./StudioBanners";

interface Stores { editor: StoreApi<EditorStoreState>; studio: StoreApi<StudioState> }

/** The video studio for one source: top bar, rail, stage and timeline, and the open panel. */
export function Studio({ api, projectId, sourceId, events }: { api: ApiLike; projectId: string; sourceId: string; events: EditorEventSource }) {
  const stores = useMemo<Stores>(() => {
    const editor = createEditorStore({ persistence: createEditorPersistence(api, projectId, sourceId), sourceId });
    return { editor, studio: createStudioStore({ api, projectId, sourceId, editor }) };
  }, [api, projectId, sourceId]);
  // The studio store's dispose() is final, and StrictMode runs each effect cleanup once before the real mount. So the
  // stores are disposed a tick after the cleanup, unless the same stores mount again meanwhile.
  const pendingDispose = useRef<{ stores: Stores; timer: ReturnType<typeof setTimeout> } | null>(null);
  useEffect(() => {
    const { editor, studio } = stores;
    if (pendingDispose.current?.stores === stores) {
      clearTimeout(pendingDispose.current.timer);
      pendingDispose.current = null;
    } else {
      void editor.getState().load();
      void studio.getState().load();
    }
    // A state change of a job for this video can change the video: a run ended or an AI
    // run just took it over. Progress ticks don't. A reload while load() runs would supersede
    // load() and leave the studio loading for good (the store's detail epoch), so such a change waits for the load to
    // finish and then re-reads the video once: load() may have read it before the change.
    let missed = false;
    const off = events.subscribe((e) => {
      editor.getState().onJobEvent(e);
      if (e.source_video_id !== sourceId || e.event_type !== "state_changed") return;
      if (studio.getState().status === "ready") void studio.getState().reloadDetail();
      else missed = true;
    });
    const offStatus = studio.subscribe((s, prev) => {
      if (!missed || s.status !== "ready" || prev.status === "ready") return;
      missed = false;
      void s.reloadDetail();
    });
    return () => {
      off();
      offStatus();
      const timer = setTimeout(() => {
        if (pendingDispose.current?.timer === timer) pendingDispose.current = null;
        studio.getState().dispose();
        editor.getState().dispose();
      }, 0);
      pendingDispose.current = { stores, timer };
    };
  }, [stores, events, sourceId]);

  const [params, setParams] = useSearchParams();
  const panel: StudioPanel = parsePanel(params.get("panel")) ?? "regions";
  const setPanel = useCallback((p: StudioPanel) => {
    setParams((prev) => { const next = new URLSearchParams(prev); next.set("panel", p); return next; }, { replace: true });
  }, [setParams]);
  const player = useRef<VideoCanvasHandle | null>(null);
  const value = useMemo<StudioContextValue>(
    () => ({ api, projectId, sourceId, ...stores, player, panel, setPanel }),
    [api, projectId, sourceId, stores, panel, setPanel],
  );
  return <StudioProvider value={value}><StudioScreen /></StudioProvider>;
}

function StudioLoading() {
  const t = useT();
  return <p role="status" className="text-muted-strong">{t("studio.loading")}</p>;
}

function StudioScreen() {
  const ctx = useStudioContext();
  const { studio, editor } = ctx;
  const studioStatus = useStore(studio, (s) => s.status);
  const studioError = useStore(studio, (s) => s.error);
  const editorStatus = useStore(editor, (e) => e.status);
  const editorError = useStore(editor, (e) => e.error);
  const loaded = useStore(editor, (e) => !!e.history?.present && !!e.derivedResources?.preview);
  const locked = useStore(studio, (s) => s.detail?.workflow_status === "ai_running");
  useStudioShortcuts(ctx, locked);
  const guard = useStudioGuard(ctx);
  // Track the job a video action queued, so the studio store sees it end and refreshes the editor.
  const videoJobId = useStore(studio, (s) => s.video.jobId);
  useJob(videoJobId);

  // While the AI holds the video, re-read it until the lock clears…
  useEffect(() => {
    if (!locked) return;
    // Not while (re)loading: the reload would supersede load() and keep the studio loading.
    const timer = setInterval(() => { if (studio.getState().status === "ready") void studio.getState().reloadDetail(); }, 3000);
    return () => clearInterval(timer);
  }, [locked, studio]);
  // …then reload the editor: AI spec changes keep the editor revision, so a stale draft would pass the save CAS (:97-103).
  const wasLocked = useRef(false);
  useEffect(() => {
    if (wasLocked.current && !locked) editor.getState().refreshResources();
    wasLocked.current = locked;
  }, [locked, editor]);

  const retry = () => { void editor.getState().load(); void studio.getState().load(); };
  let body;
  if (studioStatus === "error" || editorStatus === "error" || (editorStatus === "ready" && !loaded)) {
    body = <ErrorBanner error={studioError ?? editorError} onRetry={retry} />;
  } else if (studioStatus === "loading" || editorStatus === "loading") {
    body = <StudioLoading />;
  } else {
    body = <StudioLayout locked={locked} />;
  }
  return <><StudioCrumbs />{body}{guard.dialog}</>;
}

function StudioLayout({ locked }: { locked: boolean }) {
  const t = useT();
  const { panel, player } = useStudioContext();
  const review = panel === "review";
  // The review screen loads fresh each time it opens; an unsent note to the AI waits here meanwhile.
  const [reviewNote, setReviewNote] = useState("");
  useEffect(() => { if (review) player.current?.pause(); }, [review, player]);
  const studioBusy = useStudio((s) => s.saving || s.busy);
  const editorSaving = useEditorState((e) => e.saving);
  const listBeside = useStudio((s) => s.ui.timelineVisible && s.ui.timelineSide === "right");
  // The AI panel mounts on its first visit and then stays mounted, hidden behind other panels, so a run keeps being
  // followed. It sits outside the panel fieldset: the AI lock must not disable it.
  const [visitedAI, setVisitedAI] = useState(panel === "ai");
  if (panel === "ai" && !visitedAI) setVisitedAI(true);
  return (
    <div data-fill-height="" className="flex h-full min-h-0 flex-col overflow-hidden rounded-lg border border-border bg-surface">
      <TopBar />
      <div className="flex min-h-0 flex-1">
        <Rail />
        {review && <section aria-label={t("studio.rail.review")} className="flex min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
          <StudioBanners />
          <ReviewPanel note={reviewNote} onNoteChange={setReviewNote} />
        </section>}
        {/* Reviewing takes the whole screen. The stage and the panels stay mounted, so they come back as they were. */}
        <div hidden={review} className={cn("flex min-w-0 flex-1 flex-col overflow-y-auto", listBeside && "xl:flex-row xl:overflow-hidden")}>
          <div className={cn("contents", listBeside && "xl:flex xl:min-w-0 xl:flex-1 xl:flex-col xl:overflow-y-auto")}>
            {!review && <StudioBanners />}
            <Stage />
            <StageStatus />
          </div>
          <Timeline />
        </div>
        <section hidden={review} aria-label={t(`studio.rail.${panel}` as const)} className="w-80 shrink-0 overflow-y-auto border-l xl:w-88 2xl:w-104 border-border p-3">
          {/* Logs are read-only, so they stay usable while the video is locked or busy. */}
          {panel === "logs" ? <LogsPanel /> : (
            <fieldset disabled={locked || studioBusy || editorSaving} className="m-0 min-w-0 border-0 p-0">
              <PanelContent panel={panel} />
            </fieldset>
          )}
          {visitedAI && <div hidden={panel !== "ai"}><AIPanel /></div>}
        </section>
      </div>
    </div>
  );
}

/** The open panel. Each panel's own component replaces its slot here. */
function PanelContent({ panel }: { panel: StudioPanel }) {
  if (panel === "regions") return <RegionsPanel />;
  if (panel === "text") return <TextStylePanel />;
  if (panel === "subtitles") return <SubtitlesPanel />;
  if (panel === "audio") return <AudioPanel />;
  return null;
}
