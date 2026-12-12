import { create } from "zustand";
import type { ApiLike } from "@/lib/api/api-like";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { Project } from "@/lib/api/types";
import { toApiError } from "@/lib/use-resource";
import { getProject } from "./api";

export interface ProjectState {
  current: Project | null;
  status: "idle" | "loading" | "ready" | "missing" | "error";
  error: ApiError | null;
  open(api: ApiLike, id: string): Promise<void>;
  clear(): void;
}

let epoch = 0;
export const useProjectStore = create<ProjectState>()((set) => ({
  current: null,
  status: "idle",
  error: null,
  async open(api, id) {
    const mine = ++epoch;
    set((s) => ({ status: "loading", error: null, current: s.current?.id === id ? s.current : null }));
    try {
      const project = await getProject(api, id);
      if (mine === epoch) set({ current: project, status: "ready", error: null });
    } catch (e) {
      if (mine !== epoch) return;
      if (isApiError(e) && e.status === 404) set({ current: null, status: "missing", error: e });
      else set({ current: null, status: "error", error: toApiError(e) });
    }
  },
  clear() { epoch++; set({ current: null, status: "idle", error: null }); },
}));

/** The open project id once it is loaded; the sync engine scopes project requests with it. */
export function openProjectId(): string | null {
  const s = useProjectStore.getState();
  return s.status === "ready" ? s.current?.id ?? null : null;
}
export function useCurrentProject(): Project {
  const project = useProjectStore((s) => s.current);
  if (!project) throw new Error("useCurrentProject is only valid inside ProjectRoute.");
  return project;
}
