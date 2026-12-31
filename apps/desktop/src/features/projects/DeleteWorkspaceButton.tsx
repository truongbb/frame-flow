import { useRef, useState } from "react";
import { Link } from "react-router";
import { paths } from "@/app/paths";
import { useApi } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { notify } from "@/lib/ui/notifications";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useProjectStore } from "./project-store";

export function DeleteWorkspaceButton({ kind, id, projectId, name, onDeleted, iconOnly = false, disabled = false }: {
  kind: "project" | "batch"; id: string; projectId: string; name: string; onDeleted(): void; iconOnly?: boolean; disabled?: boolean;
}) {
  const t = useT();
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const inFlight = useRef(false);
  const dialogOpen = useRef(false);
  dialogOpen.current = open;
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
    } catch (e) {
      // Shown inside the dialog; a delete left to run in the background has no dialog, so it toasts instead.
      const err = toApiError(e); setError(err);
      if (!dialogOpen.current) notify(err.message, "error");
    }
    finally { inFlight.current = false; setPending(false); }
  }
  const label = t(`projects.delete.${kind}.label`, { name });
  const openConfirm = () => { setError(null); setOpen(true); };
  return <>
    {iconOnly
      ? <IconButton icon={Icons.delete} label={label} variant="destructive" size="sm" disabled={disabled} onClick={openConfirm} />
      : <Button type="button" variant="destructive" aria-label={label} disabled={disabled} onClick={openConfirm}><Icons.delete aria-hidden="true" />{t(`projects.delete.${kind}.button`)}</Button>}
    <ConfirmDialog
      open={open}
      title={t(`projects.delete.${kind}.title`)}
      message={t(`projects.delete.${kind}.message`, { name })}
      confirmLabel={t(`projects.delete.${kind}.confirm`)}
      pendingLabel={t("common.screens.deleting")}
      pendingText={t("projects.delete.progress")}
      backgroundHint={t("projects.delete.backgroundHint")}
      pending={pending}
      // The delete keeps running when the dialog closes; its result arrives as a notification.
      onBackground={() => setOpen(false)}
      error={error}
      errorTitle={t("projects.delete.errorTitle")}
      errorAction={isApiError(error, "PROJECT_BUSY") ? <>
        <p className="text-sm text-muted">{t("projects.delete.busyHint")}</p>
        <Link className="w-fit text-sm font-medium text-accent-strong underline-offset-4 hover:underline" to={kind === "project" ? paths.project(id) : paths.batch(projectId, id)} onClick={() => setOpen(false)}>
          {t(`projects.delete.${kind}.openTarget`)}
        </Link>
      </> : undefined}
      onConfirm={() => void remove()}
      onCancel={() => setOpen(false)}
    >
      {!pending && !error && <p className="text-sm text-muted">{t(`projects.delete.${kind}.note`)}</p>}
    </ConfirmDialog>
  </>;
}
