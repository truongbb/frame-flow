import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { paths } from "@/app/paths";
import { RenderedPreviewDialog } from "./RenderedPreviewDialog";
import { useEditorState, useStudio, useStudioContext } from "./StudioContext";
import { selectDirty } from "./studio-store";
import { useStudioSelector } from "./use-studio-spec";

/** Playing the rendered preview. The Review video screen plays it while the AI result waits for approval (ReviewPanel.tsx); otherwise it opens in a dialog. */
export function useReviewPreview(): { available: boolean; review(): void; dialog: ReactNode } {
  const { projectId, sourceId, player } = useStudioContext();
  const navigate = useNavigate();
  const dep = useEditorState((e) => e.derivedResources?.preview.dependencies.preview_render);
  const approving = useStudio((s) => s.detail?.effective_workflow_mode !== "manual" && s.detail?.workflow_status === "awaiting_approval");
  // The engine compares the preview with the saved video only; edits still in the draft make it out of date too.
  const dirty = useStudioSelector(selectDirty);
  const [open, setOpen] = useState(false);
  return {
    available: !!dep?.artifact_id,
    review: () => {
      if (approving) { navigate(paths.source(projectId, sourceId, "review")); return; }
      player.current?.pause();
      setOpen(true);
    },
    dialog: open && dep?.artifact_id
      ? <RenderedPreviewDialog projectId={projectId} artifactId={dep.artifact_id} stale={dirty || dep.state !== "current"} onClose={() => setOpen(false)} />
      : null,
  };
}
