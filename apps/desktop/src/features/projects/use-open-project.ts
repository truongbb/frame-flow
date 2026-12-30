import { useCallback, useRef, useState } from "react";
import { useNative } from "@/app/providers";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { toApiError } from "@/lib/use-resource";
import { useT } from "@/i18n";
import { openProject, type ProjectView } from "./api";

/**
 * Picks a project folder and asks the engine to open it. Without `projectId` the engine finds which registered project the
 * folder belongs to; with it ("Locate folder" on a missing project) it reconnects that project. Resolves to null when the
 * picker is cancelled or the call failed (the failure is in `error`).
 */
export function useOpenProject() {
  const t = useT();
  const api = useApi();
  const native = useNative();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const inFlight = useRef(false);
  const run = useCallback(async (projectId?: string): Promise<ProjectView | null> => {
    if (inFlight.current) return null;
    inFlight.current = true; setError(null); setPending(true);
    try {
      const root = await native.pickDirectory(t("projects.open.pickerTitle"));
      if (!root) return null;
      return await openProject(api, projectId ? { root_path: root, project_id: projectId } : { root_path: root });
    } catch (e) { setError(toApiError(e)); return null; }
    finally { inFlight.current = false; setPending(false); }
  }, [api, native, t]);
  return { run, pending, error, clearError: () => setError(null) };
}
