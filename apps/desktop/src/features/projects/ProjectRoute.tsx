import { useEffect, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { paths } from "@/app/paths";
import { EmptyState } from "@/components/app/EmptyState";
import { LoadingState } from "@/components/app/LoadingState";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { MissingProjectState } from "./MissingProjectState";
import { useProjectStore } from "./project-store";
import { forgetRecentProject, recordRecentProject } from "./recent";

/** Opens the project whenever the route id or the connection generation changes, and renders nested routes when ready. */
export function ProjectRoute({ children }: { children: ReactNode }) {
  const t = useT();
  const { projectId = "" } = useParams();
  const api = useApi();
  const navigate = useNavigate();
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
  if (status === "missing") {
    return <EmptyState
      icon={Icons.folder}
      title={t("projects.route.notFound")}
      description={t("projects.route.notFoundHelp")}
      action={<Button asChild variant="outline"><Link to={paths.projects}><Icons.back aria-hidden="true" />{t("projects.route.back")}</Link></Button>}
    />;
  }
  if (status === "unavailable") {
    return <MissingProjectState
      projectId={projectId}
      project={current?.id === projectId ? current : null}
      onLocated={(project) => { if (project.id !== projectId) navigate(paths.project(project.id)); else void useProjectStore.getState().open(api, projectId); }}
      onDeleted={() => { forgetRecentProject(projectId); navigate(paths.projects); }}
    />;
  }
  if (status === "error") return <ErrorBanner error={error} onRetry={() => void useProjectStore.getState().open(api, projectId)} />;
  // While a reload for a new connection generation is in flight, keep the already-open project's routes mounted.
  if (current?.id !== projectId) return <LoadingState label={t("projects.route.opening")} />;
  return <>{children}</>;
}
