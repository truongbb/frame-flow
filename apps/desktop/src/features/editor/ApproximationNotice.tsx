import type { ApiLike } from "@/lib/api/api-like";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { exportFullVideo, generateAllVoices, rebuildVoiceTrack, renderPreview } from "./actions";
import { useState, type ReactNode } from "react";
import { useStore } from "zustand";
export function ApproximationNotice({
  api,
  store,
  projectId,
  sourceId,
  actions,
}: {
  api: ApiLike;
  store: StoreApi<EditorStoreState>;
  projectId: string;
  sourceId: string;
  actions?: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [rebuildBusy, setRebuildBusy] = useState(false);
  const preview = useStore(
    store,
    (s) => s.derivedResources?.preview.dependencies.preview_render,
  );
  // `engine_changed` is set by the engine when the saved voice was made with another engine than the video now uses.
  const voiceTrack = useStore(store, (s) => s.derivedResources?.preview.dependencies.voice_track);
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
      {notice && <p role="status">{notice}</p>}
      <div className="section-actions" role="group" aria-label="Video actions">
      {actions}
      {voiceTrack?.state === "stale" && <button type="button" className="button secondary" disabled={rebuildBusy} onClick={() => {
        setRebuildBusy(true); setError(null);
        const action = voiceTrack.engine_changed ? generateAllVoices : rebuildVoiceTrack;
        void action(api, store, projectId, sourceId)
          .catch((e) => setError(e instanceof Error ? e.message : "Voice track could not be rebuilt"))
          .finally(() => setRebuildBusy(false));
      }}>{rebuildBusy ? (voiceTrack.engine_changed ? "Generating voice…" : "Rebuilding voice…") : (voiceTrack.engine_changed ? "Regenerate voice" : "Rebuild voice track")}</button>}
      <button
        type="button"
        className="button primary"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setError(null);
          setNotice(null);
          void renderPreview(api, store, projectId, sourceId)
            .then(() => setNotice("Preview queued (up to 60 seconds)."))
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
      <button type="button" className="button primary" disabled={busy} onClick={() => {
        setBusy(true); setError(null); setNotice(null);
        void exportFullVideo(api, store, projectId, sourceId)
          .then(() => setNotice("Full video export queued."))
          .catch((e) => setError(e instanceof Error ? e.message : "Video export could not be queued"))
          .finally(() => setBusy(false));
      }}>Export full video</button>
      </div>
    </aside>
  );
}
