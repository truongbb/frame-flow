import { Link } from "react-router";
import { paths } from "@/app/paths";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import type { ProjectView } from "./api";
import { DeleteWorkspaceButton } from "./DeleteWorkspaceButton";
import { useOpenProject } from "./use-open-project";

/** Full-page state for a project whose folder is missing: locate it, delete it, or go back. `project` is null when the engine did not say which one. */
export function MissingProjectState({ projectId, project, onLocated, onDeleted }: { projectId: string; project: ProjectView | null; onLocated(project: ProjectView): void; onDeleted(): void }) {
  const t = useT();
  const opener = useOpenProject();
  async function locate() {
    const opened = await opener.run(projectId);
    if (!opened) return;
    notify(t("projects.open.located", { name: opened.name }), "success");
    onLocated(opened);
  }
  return <div className="flex flex-col gap-4">
    <EmptyState
      icon={Icons.folder}
      title={t("projects.route.folderMissing")}
      description={project ? t("projects.route.folderMissingHelp", { name: project.name, path: project.root_path }) : t("projects.route.folderMissingHelpUnknown")}
      action={<div className="flex flex-wrap items-center justify-center gap-2">
        <Button type="button" disabled={opener.pending} onClick={() => void locate()}><Icons.folder aria-hidden="true" />{opener.pending ? t("projects.open.opening") : t("projects.missing.locate")}</Button>
        <DeleteWorkspaceButton kind="project" id={projectId} projectId={projectId} name={project?.name ?? projectId} onDeleted={onDeleted} />
        <Button asChild variant="outline"><Link to={paths.projects}><Icons.back aria-hidden="true" />{t("projects.route.back")}</Link></Button>
      </div>}
    />
    <ErrorBanner error={opener.error} onDismiss={opener.clearError} />
  </div>;
}
