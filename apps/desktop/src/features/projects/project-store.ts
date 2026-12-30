import { create } from "zustand";
import type { ApiLike } from "@/lib/api/api-like";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { PROJECT_FOLDER_MISSING_EVENT } from "@/lib/api/client";
import { toApiError } from "@/lib/use-resource";
import { getProject, isFolderMissingError, isProjectMissing, type ProjectView } from "./api";

export interface ProjectState {
  current: ProjectView | null;
  /** `unavailable`: the project is registered but its folder is gone (`current` is null only when the engine did not say which project). */
  status: "idle" | "loading" | "ready" | "missing" | "unavailable" | "error";
  error: ApiError | null;
  open(api: ApiLike, id: string): Promise<void>;
  /** Replaces the open project with a fresher copy (for example after a move changed `root_path`). */
  replace(project: ProjectView): void;
  clear(): void;
}

let epoch = 0;
export const useProjectStore = create<ProjectState>()((set) => ({
  current: null,
  status: "idle",
  error: null,
  async open(api, id) {
    const mine = ++epoch;
    set((s) => ({ status: "loading", error: null, current: s.current?.id === id && !isProjectMissing(s.current) ? s.current : null }));
    try {
      const project = await getProject(api, id);
      if (mine !== epoch) return;
      if (isProjectMissing(project)) set({ current: project, status: "unavailable", error: null });
      else set({ current: project, status: "ready", error: null });
    } catch (e) {
      if (mine !== epoch) return;
      if (isApiError(e) && e.status === 404) set({ current: null, status: "missing", error: e });
      else if (isFolderMissingError(e)) set((s) => ({ current: s.current?.id === id ? s.current : null, status: "unavailable", error: null }));
      else set({ current: null, status: "error", error: toApiError(e) });
    }
  },
  replace(project) {
    set((s) => (s.current?.id === project.id ? { current: project, status: isProjectMissing(project) ? "unavailable" : s.status } : s));
  },
  clear() { epoch++; set({ current: null, status: "idle", error: null }); },
}));

if (typeof window !== "undefined") {
  window.addEventListener(PROJECT_FOLDER_MISSING_EVENT, (event) => {
    const id = (event as CustomEvent<{ projectId?: string }>).detail?.projectId;
    const { current } = useProjectStore.getState();
    if (current && current.id === id) useProjectStore.setState({ current: { ...current, available: false }, status: "unavailable", error: null });
  });
}

/** The open project id once it is loaded; the sync engine scopes project requests with it. */
export function openProjectId(): string | null {
  const s = useProjectStore.getState();
  return s.status === "ready" ? s.current?.id ?? null : null;
}
export function useCurrentProject(): ProjectView {
  const project = useProjectStore((s) => s.current);
  if (!project) throw new Error("useCurrentProject is only valid inside ProjectRoute.");
  return project;
}
