import { useEffect, type ReactNode } from "react";
import { Link, useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { paths } from "@/app/paths";
import { useProjectStore } from "./project-store";
import { forgetRecentProject, recordRecentProject } from "./recent";

/** Opens the project whenever the route id or the connection generation changes, and renders nested routes when ready. */
export function ProjectRoute({ children }: { children: ReactNode }) {
  const { projectId = "" } = useParams();
  const api = useApi();
  const generation = useGeneration();
  const status = useProjectStore((s) => s.status);
  const current = useProjectStore((s) => s.current);
  const error = useProjectStore((s) => s.error);
  useEffect(() => {
    let cancelled = false;
    void useProjectStore.getState().open(api, projectId).then(() => {
      if (cancelled) return;
      const s = useProjectStore.getState();
      if (s.status === "ready" && s.current?.id === projectId) recordRecentProject(projectId, new Date().toISOString());
      else if (s.status === "missing") forgetRecentProject(projectId);
    });
    return () => { cancelled = true; };
  }, [api, projectId, generation]);
  useEffect(() => () => useProjectStore.getState().clear(), []);
  if (status === "missing") return <div className="empty-state"><h3>Project not found</h3><p>It may have been removed.</p><Link className="button secondary" to={paths.projects}>Back to Projects</Link></div>;
  if (status === "error") return <ErrorBanner error={error} onRetry={() => void useProjectStore.getState().open(api, projectId)} />;
  // While a reload for a new connection generation is in flight, keep the already-open project's routes mounted.
  if (current?.id !== projectId) return <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Opening project…</h3></div>;
  return <>{children}</>;
}
