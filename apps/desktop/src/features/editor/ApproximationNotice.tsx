import type { ApiLike } from "@/lib/api/api-like";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { exportFullVideo, generateAllVoices, rebuildVoiceTrack, renderPreview } from "./actions";
import { useEffect, useState, type ReactNode } from "react";
import { useStore } from "zustand";
import { useJob } from "@/features/jobs/sync-context";
import { Link } from "react-router";
import { paths } from "@/app/paths";
export function ApproximationNotice({
  api,
  store,
  projectId,
  sourceId,
  actions,
  externalBusy = false,
}: {
  api: ApiLike;
  store: StoreApi<EditorStoreState>;
  projectId: string;
  sourceId: string;
  actions?: ReactNode | ((disabled: boolean) => ReactNode);
  externalBusy?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [rebuildBusy, setRebuildBusy] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId);
  const jobState = job?.state;
  const preview = useStore(
    store,
    (s) => s.derivedResources?.preview.dependencies.preview_render,
  );
  // `engine_changed` is set by the engine when the saved voice was made with another engine than the video now uses.
  const voiceTrack = useStore(store, (s) => s.derivedResources?.preview.dependencies.voice_track);
  const finalRender = useStore(store, (s) => s.derivedResources?.preview.dependencies.render);
  const pendingJob = [preview?.job_state, finalRender?.job_state].some((state) => ["created", "queued", "running"].includes(state ?? ""));
  const queuedAction = !!jobId && (!job || !["completed", "failed", "cancelled"].includes(job.state));
  const videoActionsDisabled = externalBusy || busy || rebuildBusy || queuedAction || pendingJob;
  useEffect(() => {
    if (jobState && ["completed", "failed", "cancelled"].includes(jobState)) {
      void store.getState().refreshResources();
    }
  }, [jobState, store]);
  const statusNotice = jobState === "completed" ? "Processing completed. You can review the saved results."
    : jobState === "failed" || jobState === "cancelled" ? "The job did not complete. You can try again." : notice;
  return (
    <aside role="note" className="approximation-notice">
      <p>
        Preview renders up to 60 seconds at lower quality. Export full video creates
        the complete video at your output quality, without a separate approval step.
      </p>
      <p className="muted">
        Rendered preview: {preview?.state ?? "none"}
        {preview?.job_state ? ` · ${preview.job_state}` : ""}
      </p>
      {voiceTrack?.engine_changed && <p role="status" className="muted">Voice cần gen lại</p>}
      {error && <p role="alert">{error}</p>}
      {statusNotice && <p role="status">{statusNotice}</p>}
      <div className="section-actions" role="group" aria-label="Video actions">
      {typeof actions === "function" ? actions(videoActionsDisabled) : actions}
      {preview?.artifact_id && <Link className="button secondary" to={`${paths.editor(projectId, sourceId)}?view=approve`}>Review video</Link>}
      {voiceTrack?.state === "stale" && <button type="button" className="button secondary" disabled={videoActionsDisabled} onClick={() => {
        setRebuildBusy(true); setError(null);
        const action = voiceTrack.engine_changed ? generateAllVoices : rebuildVoiceTrack;
        void action(api, store, projectId, sourceId)
          .then((result) => setJobId(result.job_id))
          .catch((e) => setError(e instanceof Error ? e.message : "Voice track could not be rebuilt"))
          .finally(() => setRebuildBusy(false));
      }}>{rebuildBusy ? (voiceTrack.engine_changed ? "Generating voice…" : "Rebuilding voice…") : (voiceTrack.engine_changed ? "Regenerate voice" : "Rebuild voice track")}</button>}
      <button
        type="button"
        className="button primary"
        disabled={videoActionsDisabled}
        onClick={() => {
          setBusy(true);
          setError(null);
          setNotice(null);
          void renderPreview(api, store, projectId, sourceId)
          .then((result) => { setJobId(result.job_id); setNotice("Preview queued (up to 60 seconds)."); })
            .catch((e) =>
              setError(
                e instanceof Error ? e.message : "Preview could not be queued",
              ),
            )
            .finally(() => setBusy(false));
        }}
      >
        Render preview
      </button>
      <button type="button" className="button primary" disabled={videoActionsDisabled} onClick={() => {
        setBusy(true); setError(null); setNotice(null);
        void exportFullVideo(api, store, projectId, sourceId)
          .then((result) => { setJobId(result.job_id); setNotice("Full video export queued."); })
          .catch((e) => setError(e instanceof Error ? e.message : "Video export could not be queued"))
          .finally(() => setBusy(false));
      }}>Export full video</button>
      </div>
    </aside>
  );
}
