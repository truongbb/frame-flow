import { useEffect, useRef, useState } from "react";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useProjectStore } from "./project-store";

export function DeleteWorkspaceButton({ kind, id, projectId, name, onDeleted, iconOnly = false }: {
  kind: "project" | "batch"; id: string; projectId: string; name: string; onDeleted(): void; iconOnly?: boolean;
}) {
  const t = useT();
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const inFlight = useRef(false);
  // ConfirmDialog has no Radix trigger, so return focus to the invoking button when it closes.
  const trigger = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !open) trigger.current?.focus();
    wasOpen.current = open;
  }, [open]);
  async function remove() {
    if (inFlight.current) return;
    inFlight.current = true; setPending(true); setError(null);
    try {
      const result = await api.delete<{ cleanup_pending: boolean }>(
        `/${kind === "project" ? "projects" : "batches"}/${encodeURIComponent(id)}?delete_files=true`,
        { projectId },
      );
      notify(result.cleanup_pending ? t(`projects.delete.${kind}.cleanupPending`) : t(`projects.delete.${kind}.done`), result.cleanup_pending ? "warning" : "success");
      setOpen(false);
      onDeleted();
      if (kind === "project" && useProjectStore.getState().current?.id === id) {
        useProjectStore.getState().clear();
      }
    } catch (e) { setError(toApiError(e)); }
    finally { inFlight.current = false; setPending(false); }
  }
  const label = t(`projects.delete.${kind}.label`, { name });
  const openConfirm = () => { setError(null); setOpen(true); };
  return <>
    {iconOnly
      ? <IconButton ref={trigger} icon={Icons.delete} label={label} size="sm" className="text-danger hover:bg-danger-bg hover:text-danger" onClick={openConfirm} />
      : <Button ref={trigger} type="button" variant="destructive" size="sm" aria-label={label} onClick={openConfirm}>{t(`projects.delete.${kind}.button`)}</Button>}
    <ConfirmDialog
      open={open}
      title={t(`projects.delete.${kind}.title`)}
      message={t(`projects.delete.${kind}.message`, { name })}
      confirmLabel={pending ? t("common.screens.deleting") : t(`projects.delete.${kind}.confirm`)}
      pending={pending}
      onConfirm={() => void remove()}
      onCancel={() => setOpen(false)}
    >
      <p className="text-sm text-muted">{t(`projects.delete.${kind}.note`)}</p>
      <ErrorBanner error={error} />
    </ConfirmDialog>
  </>;
}
