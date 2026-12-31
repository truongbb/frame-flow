import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { useApi } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Field } from "@/components/app/Field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useT } from "@/i18n";
import { toApiError } from "@/lib/use-resource";
import { createProject, listProjects } from "./api";

export function CreateProjectDialog({ onClose, recap = false }: { onClose(): void; recap?: boolean }) {
  const t = useT();
  const api = useApi();
  const native = useNative();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [folder, setFolder] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [duplicate, setDuplicate] = useState(false);
  // Rendered without a Radix trigger, so remember the invoking control and return focus to it on close.
  const [returnFocus] = useState(() => document.activeElement instanceof HTMLElement ? document.activeElement : null);
  const fieldErrors = error?.fieldErrors ?? {};
  const nameOk = name.trim().length >= 1 && name.trim().length <= 200;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !nameOk || !folder) return;
    setBusy(true); setError(null); setDuplicate(false);
    try {
      const project = await createProject(api, { name: name.trim(), root_path: folder });
      navigate(recap ? paths.recap(project.id) : paths.project(project.id));
      onClose();
    } catch (e) {
      const err = toApiError(e);
      setDuplicate(isApiError(err, "DUPLICATE_PROJECT_ROOT"));
      setError(err);
      setBusy(false);
    }
  }
  async function openExisting() {
    setBusy(true);
    try {
      const match = (await listProjects(api)).find((p) => p.root_path === folder);
      if (match) { navigate(recap ? paths.recap(match.id) : paths.project(match.id)); onClose(); return; }
      setBusy(false);
    } catch (e) { setError(toApiError(e)); setBusy(false); }
  }
  const rootErrors = fieldErrors["body.root_path"] ?? [];
  const nameErrors = fieldErrors["body.name"] ?? [];
  const generalError = error && !duplicate && rootErrors.length === 0 && nameErrors.length === 0 ? error : null;
  function chooseFolder() {
    void native.pickDirectory().then((p) => { if (p) { setFolder(p); setError(null); setDuplicate(false); } }).catch((e: unknown) => setError(toApiError(e)));
  }
  return <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
    <DialogContent onCloseAutoFocus={(event) => { event.preventDefault(); returnFocus?.focus(); }}>
      <form className="flex flex-col gap-4" onSubmit={(e) => void submit(e)}>
        <DialogHeader>
          <DialogTitle>{t("projects.create.title")}</DialogTitle>
          <DialogDescription>{t("projects.create.intro")}</DialogDescription>
        </DialogHeader>
        <Field label={t("projects.create.name")} htmlFor="project-name" error={nameErrors}>
          <Input id="project-name" maxLength={200} value={name} onChange={(e) => setName(e.target.value)} placeholder={t("projects.create.namePlaceholder")} disabled={busy} aria-invalid={nameErrors.length > 0} />
        </Field>
        <Field label={t("projects.create.folder")} htmlFor="project-folder">
          <div className="flex items-center gap-2">
            <Input id="project-folder" readOnly value={folder} placeholder={t("projects.create.folderPlaceholder")} aria-invalid={rootErrors.length > 0} aria-describedby="project-folder-errors" />
            <Button type="button" variant="outline" className="shrink-0" disabled={busy} onClick={chooseFolder}>{t("common.screens.chooseFolder")}</Button>
          </div>
          {/* Field does not give its errors ids, so the folder errors render here where the input can reference them. */}
          <div id="project-folder-errors" className="flex flex-col gap-1.5">
            {rootErrors.map((m) => <p key={m} role="alert" className="text-sm text-danger">{m}</p>)}
            {duplicate && <p role="alert" className="flex flex-wrap items-center gap-1 text-sm text-danger">
              {t("projects.create.duplicate")}
              <Button type="button" variant="link" size="sm" className="h-auto px-0" disabled={busy} onClick={() => void openExisting()}>{t("projects.create.openExisting")}</Button>
            </p>}
          </div>
        </Field>
        <ErrorBanner error={generalError} />
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !nameOk || !folder}>{busy ? t("projects.create.creating") : t("projects.create.create")}</Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}
