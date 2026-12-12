import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { useApi } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { Modal } from "@/lib/ui/Modal";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError } from "@/lib/use-resource";
import { createProject, listProjects } from "./api";

export function CreateProjectDialog({ onClose }: { onClose(): void }) {
  const api = useApi();
  const native = useNative();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [folder, setFolder] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [duplicate, setDuplicate] = useState(false);
  const fieldErrors = error?.fieldErrors ?? {};
  const nameOk = name.trim().length >= 1 && name.trim().length <= 200;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !nameOk || !folder) return;
    setBusy(true); setError(null); setDuplicate(false);
    try {
      const project = await createProject(api, { name: name.trim(), root_path: folder });
      navigate(paths.project(project.id));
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
      if (match) { navigate(paths.project(match.id)); onClose(); return; }
      setBusy(false);
    } catch (e) { setError(toApiError(e)); setBusy(false); }
  }
  const rootErrors = fieldErrors["body.root_path"] ?? [];
  const nameErrors = fieldErrors["body.name"] ?? [];
  const generalError = error && !duplicate && rootErrors.length === 0 && nameErrors.length === 0 ? error : null;
  return <Modal title="New project" eyebrow="A FRESH START" onClose={onClose} busy={busy} className="create-dialog">
    <form onSubmit={(e) => void submit(e)}>
      <p className="dialog-intro">Choose a name and a folder. FrameFlow keeps working files and outputs inside it.</p>
      <label className="form-label" htmlFor="project-name">Name</label>
      <input id="project-name" className="form-input" maxLength={200} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Weekend in Hội An" disabled={busy} aria-invalid={nameErrors.length > 0} />
      {nameErrors.map((m) => <p key={m} className="field-error">{m}</p>)}
      <label className="form-label" htmlFor="project-folder">Folder</label>
      <div className="folder-input">
        <input id="project-folder" className="form-input" readOnly value={folder} placeholder="No folder chosen" aria-invalid={rootErrors.length > 0} aria-describedby="folder-errors" />
        <button type="button" className="button secondary" disabled={busy} onClick={() => { void native.pickDirectory().then((p) => { if (p) { setFolder(p); setError(null); setDuplicate(false); } }).catch((e: unknown) => setError(toApiError(e))); }}>Choose folder…</button>
      </div>
      <div id="folder-errors">
        {rootErrors.map((m) => <p key={m} className="field-error">{m}</p>)}
        {duplicate && <p className="field-error">This folder is already a project <button type="button" className="text-button" onClick={() => void openExisting()}>Open it</button></p>}
      </div>
      <ErrorBanner error={generalError} />
      <div className="dialog-actions">
        <button type="button" className="button secondary" disabled={busy} onClick={onClose}>Cancel</button>
        <button type="submit" className="button primary" disabled={busy || !nameOk || !folder}>{busy ? "Creating…" : "Create"}</button>
      </div>
    </form>
  </Modal>;
}
