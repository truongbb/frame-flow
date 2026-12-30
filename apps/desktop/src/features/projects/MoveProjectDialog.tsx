import { useState, type FormEvent } from "react";
import { useNative } from "@/app/providers";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError } from "@/lib/use-resource";
import { Field } from "@/components/app/Field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useT } from "@/i18n";
import { moveProject, type ProjectView } from "./api";

/** The folder the engine will create inside `destination`: its name is the last segment of the current path. */
function movedPath(rootPath: string, destination: string): string {
  const name = rootPath.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? "";
  const sep = destination.includes("\\") && !destination.includes("/") ? "\\" : "/";
  return `${destination.replace(/[\\/]+$/, "")}${sep}${name}`;
}

/** Moves a project folder into a chosen destination. Moving across disks can take minutes, so the dialog cannot be closed while it runs. */
export function MoveProjectDialog({ project, onClose, onMoved }: { project: ProjectView; onClose(): void; onMoved(project: ProjectView): void }) {
  const t = useT();
  const api = useApi();
  const native = useNative();
  const [destination, setDestination] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  // Rendered without a Radix trigger, so remember the invoking control and return focus to it on close.
  const [returnFocus] = useState(() => document.activeElement instanceof HTMLElement ? document.activeElement : null);

  function chooseFolder() {
    void native.pickDirectory(t("projects.move.pickerTitle")).then((p) => { if (p) { setDestination(p); setError(null); } }).catch((e: unknown) => setError(toApiError(e)));
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !destination) return;
    setBusy(true); setError(null);
    try {
      const moved = await moveProject(api, project.id, destination);
      if (moved.old_folder_left) notify(t("projects.move.oldLeft", { path: moved.root_path, old: moved.old_folder_left }), "warning");
      else notify(t("projects.move.done", { path: moved.root_path }), "success");
      onMoved(moved);
      onClose();
    } catch (e) { setError(toApiError(e)); setBusy(false); }
  }
  const lock = (event: Event) => { if (busy) event.preventDefault(); };
  return <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
    <DialogContent
      showCloseButton={!busy}
      aria-busy={busy || undefined}
      onEscapeKeyDown={lock}
      onPointerDownOutside={lock}
      onInteractOutside={lock}
      onCloseAutoFocus={(event) => { event.preventDefault(); returnFocus?.focus(); }}
    >
      <form className="flex flex-col gap-4" onSubmit={(e) => void submit(e)}>
        <DialogHeader>
          <DialogTitle>{t("projects.move.title")}</DialogTitle>
          <DialogDescription>{t("projects.move.intro", { name: project.name })}</DialogDescription>
        </DialogHeader>
        <Field label={t("projects.move.current")} htmlFor="move-current">
          <Input id="move-current" readOnly value={project.root_path} title={project.root_path} />
        </Field>
        <Field label={t("projects.move.destination")} htmlFor="move-destination">
          <div className="flex items-center gap-2">
            <Input id="move-destination" readOnly value={destination} title={destination} placeholder={t("projects.move.destinationPlaceholder")} />
            <Button type="button" variant="outline" className="shrink-0" disabled={busy} onClick={chooseFolder}>{t("common.screens.chooseFolder")}</Button>
          </div>
          {destination && <p className="truncate text-sm text-muted" title={movedPath(project.root_path, destination)}>{t("projects.move.result", { path: movedPath(project.root_path, destination) })}</p>}
        </Field>
        {busy && <p role="status" className="text-sm text-muted">{t("projects.move.wait")}</p>}
        <ErrorBanner error={error} />
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !destination}>{busy ? t("projects.move.moving") : t("projects.move.confirm")}</Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}
