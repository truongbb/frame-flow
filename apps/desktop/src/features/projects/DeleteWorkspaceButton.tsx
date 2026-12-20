import { useRef, useState } from "react";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { Modal } from "@/lib/ui/Modal";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { useProjectStore } from "./project-store";
import { Icon } from "@/lib/ui/Icon";

export function DeleteWorkspaceButton({ kind, id, projectId, name, onDeleted, iconOnly = false }: {
  kind: "project" | "batch"; id: string; projectId: string; name: string; onDeleted(): void; iconOnly?: boolean;
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const inFlight = useRef(false);
  async function remove() {
    if (inFlight.current) return;
    inFlight.current = true; setPending(true); setError(null);
    try {
      const result = await api.delete<{ cleanup_pending: boolean }>(
        `/${kind === "project" ? "projects" : "batches"}/${encodeURIComponent(id)}?delete_files=true`,
        { projectId },
      );
      notify(result.cleanup_pending ? "Deleted from the library. Some files could not be removed; FrameFlow will retry cleanup on next launch." : `${kind === "project" ? "Project" : "Batch"} and generated files deleted.`, result.cleanup_pending ? "warning" : "success");
      setOpen(false);
      onDeleted();
      if (kind === "project" && useProjectStore.getState().current?.id === id) {
        useProjectStore.getState().clear();
      }
    } catch (e) { setError(toApiError(e)); }
    finally { inFlight.current = false; setPending(false); }
  }
  return <>
    <button type="button" className={`button danger small${iconOnly ? " icon-only project-delete-button" : ""}`} aria-label={`Delete ${kind} ${name}`} title={`Delete ${kind} ${name}`} onClick={() => { setError(null); setOpen(true); }}>
      {iconOnly ? <Icon name="trash" size={16} /> : `Delete ${kind}`}
    </button>
    {open && <Modal title={`Delete ${kind}?`} busy={pending} onClose={() => setOpen(false)}>
      <p className="dialog-intro">Permanently delete “{name}”, its videos, subtitles, generated audio, working files and outputs? This cannot be undone. Files still used by another batch and unrelated files in the project folder are kept.</p>
      <p className="muted">Cancel running or queued jobs before deleting.</p>
      <ErrorBanner error={error} />
      <div className="dialog-actions">
        <button type="button" className="button secondary" disabled={pending} onClick={() => setOpen(false)}>Cancel</button>
        <button type="button" className="button danger" disabled={pending} onClick={() => void remove()}>{pending ? "Deleting…" : "Delete and remove files"}</button>
      </div>
    </Modal>}
  </>;
}
