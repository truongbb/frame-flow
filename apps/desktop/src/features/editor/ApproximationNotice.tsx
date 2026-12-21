import type { ApiLike } from "@/lib/api/api-like";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { generateAllVoices, rebuildVoiceTrack, renderPreview } from "./actions";
import { useState } from "react";
import { useStore } from "zustand";
export function ApproximationNotice({
  api,
  store,
  projectId,
  sourceId,
}: {
  api: ApiLike;
  store: StoreApi<EditorStoreState>;
  projectId: string;
  sourceId: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [voiceBusy, setVoiceBusy] = useState(false);
  const preview = useStore(
    store,
    (s) => s.derivedResources?.preview.dependencies.preview_render,
  );
  // `engine_changed` is set by the engine when the saved voice was made with another engine than the video now uses.
  const voiceTrack = useStore(store, (s) => s.derivedResources?.preview.dependencies.voice_track);
  return (
    <aside role="note" className="approximation-notice">
      <p>
        Preview is approximate: subtitle typography, blur, volume above 100% and
        audio tempo can differ from the final video. Render a preview to check.
      </p>
      <p className="muted">
        Rendered preview: {preview?.state ?? "none"}
        {preview?.job_state ? ` · ${preview.job_state}` : ""}
      </p>
      {voiceTrack?.engine_changed && <p role="status" className="muted">Voice cần gen lại</p>}
      {error && <p role="alert">{error}</p>}
      {voiceTrack?.state === "stale" && <button type="button" className="button secondary" disabled={voiceBusy} onClick={() => {
        setVoiceBusy(true); setError(null);
        const action = voiceTrack.engine_changed ? generateAllVoices : rebuildVoiceTrack;
        void action(api, store, projectId, sourceId)
          .catch((e) => setError(e instanceof Error ? e.message : "Voice track could not be rebuilt"))
          .finally(() => setVoiceBusy(false));
      }}>{voiceBusy ? (voiceTrack.engine_changed ? "Generating voice…" : "Rebuilding voice…") : (voiceTrack.engine_changed ? "Regenerate voice" : "Rebuild voice track")}</button>}
      <button
        type="button"
        className="button primary"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setError(null);
          void renderPreview(api, store, projectId, sourceId)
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
    </aside>
  );
}
