import type { ApiLike } from "@/lib/api/api-like";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { renderPreview } from "./actions";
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
  const preview = useStore(
    store,
    (s) => s.derivedResources?.preview.dependencies.preview_render,
  );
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
      {error && <p role="alert">{error}</p>}
      <button
        type="button"
        className="button secondary"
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
