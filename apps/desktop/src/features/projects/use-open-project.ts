import { useCallback, useEffect, useRef, useState } from "react";
import { useNative } from "@/app/providers";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { notify } from "@/lib/ui/notifications";
import { toApiError } from "@/lib/use-resource";
import { useT } from "@/i18n";
import { openProject, type ProjectView } from "./api";

/** The last segment of a folder path, whichever separator it uses; the path itself when it has none. */
export function folderName(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  return trimmed.split(/[\\/]/).pop() || path;
}

/**
 * "Locate folder" for one missing project: picks a folder, then asks the engine to reconnect that project to it. `pending`
 * starts only once a folder is chosen (the picker itself shows nothing), and stays on through `onOpened`, so the card keeps
 * its loading state until the caller has refreshed the list. Each hook instance guards only its own request, so several
 * cards can locate at once. Resolves to null when the picker is cancelled or the call failed (the failure is in `error`).
 */
export function useOpenProject() {
  const t = useT();
  const api = useApi();
  const native = useNative();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const busy = useRef(false);
  const run = useCallback(async (projectId: string, onOpened?: (project: ProjectView) => void | Promise<void>): Promise<ProjectView | null> => {
    if (busy.current) return null;
    busy.current = true;
    try {
      let root: string | null;
      try { root = await native.pickDirectory(t("projects.open.pickerTitle")); } catch (e) { setError(toApiError(e)); return null; }
      if (!root) return null;
      setError(null); setPending(true);
      try {
        const project = await openProject(api, { root_path: root, project_id: projectId });
        await onOpened?.(project);
        return project;
      } catch (e) { setError(toApiError(e)); return null; }
      finally { setPending(false); }
    } finally { busy.current = false; }
  }, [api, native, t]);
  return { run, pending, error, clearError: () => setError(null) };
}

/** A folder the user chose to open whose request is still running, or failed. */
export interface PendingOpen {
  id: string;
  rootPath: string;
  name: string;
  error: ApiError | null;
  /** Set once the engine answered, so the list can hide this placeholder as soon as the real card is there. */
  projectId: string | null;
}

/**
 * "Open project": every chosen folder becomes its own pending entry with its own request, so several can run at once.
 * Nothing is pending while the picker is open or after it is cancelled. A finished entry removes itself once `onOpened`
 * (which should refresh the list) is done; a failed one stays, with its error, until dismissed.
 */
export function useOpenProjects(onOpened: (project: ProjectView) => void | Promise<void>) {
  const t = useT();
  const api = useApi();
  const native = useNative();
  const [opens, setOpens] = useState<PendingOpen[]>([]);
  const picking = useRef(false);
  const sequence = useRef(0);
  const opened = useRef(onOpened);
  useEffect(() => { opened.current = onOpened; });
  const patch = useCallback((id: string, change: Partial<PendingOpen>) => setOpens((list) => list.map((o) => (o.id === id ? { ...o, ...change } : o))), []);
  const dismiss = useCallback((id: string) => setOpens((list) => list.filter((o) => o.id !== id)), []);
  const open = useCallback(async () => {
    if (picking.current) return; // one native picker at a time; requests are not limited
    picking.current = true;
    let root: string | null;
    try { root = await native.pickDirectory(t("projects.open.pickerTitle")); }
    catch (e) { notify(toApiError(e).message, "error"); return; }
    finally { picking.current = false; }
    if (!root) return;
    const id = `open-${++sequence.current}`;
    setOpens((list) => [{ id, rootPath: root, name: folderName(root), error: null, projectId: null }, ...list]);
    let project: ProjectView;
    try { project = await openProject(api, { root_path: root }); }
    catch (e) { patch(id, { error: toApiError(e) }); return; }
    patch(id, { projectId: project.id });
    try { await opened.current(project); } finally { dismiss(id); }
  }, [api, native, t, patch, dismiss]);
  return { opens, open, dismiss };
}
