import type { ApiLike } from "@/lib/api/api-like";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { renderPreview } from "./actions";
import { useState } from "react";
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
  return (
    <aside role="note" className="approximation-notice">
      <p>
        Preview is approximate: subtitle typography, blur, volume above 100% and
        audio tempo can differ from the final video. Render a preview to check.
      </p>
      <button
        type="button"
        className="button secondary"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          void renderPreview(api, store, projectId, sourceId).finally(() =>
            setBusy(false),
          );
        }}
      >
        Render preview
      </button>
    </aside>
  );
}
