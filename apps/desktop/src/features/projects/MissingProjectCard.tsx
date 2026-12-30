import { Icons } from "@/components/app/icons";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import type { ProjectView } from "./api";
import { DeleteWorkspaceButton } from "./DeleteWorkspaceButton";
import { ProjectCardSummary } from "./ProjectCardSummary";
import { useOpenProject } from "./use-open-project";

/** A project whose folder is gone: not a link, since nothing but locating or deleting it can work. */
export function MissingProjectCard({ project, onLocated, onDeleted }: { project: ProjectView; onLocated(project: ProjectView): void; onDeleted(): void }) {
  const t = useT();
  const opener = useOpenProject();
  async function locate() {
    const opened = await opener.run(project.id);
    if (!opened) return;
    notify(t("projects.open.located", { name: opened.name }), "success");
    onLocated(opened);
  }
  return <div className="flex h-full flex-col gap-3 rounded-lg border border-warn-border bg-surface p-4" role="group" aria-label={t("projects.missing.cardLabel", { name: project.name })} aria-describedby={`project-summary-${project.id}`}>
    <span className="flex min-w-0 items-center gap-3 pr-8">
      <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-warn-bg text-warn"><Icons.folder aria-hidden="true" className="size-4" /></span>
      <strong className="truncate text-md font-semibold text-text-strong">{project.name}</strong>
    </span>
    <div className="flex flex-col gap-1.5">
      <StatusBadge tone="warn" icon={Icons.warning}>{t("projects.missing.badge")}</StatusBadge>
      <span className="truncate text-sm text-muted line-through decoration-muted/50" title={project.root_path}>{project.root_path}</span>
      <p className="text-sm text-muted">{t("projects.missing.help")}</p>
    </div>
    <ProjectCardSummary projectId={project.id} id={`project-summary-${project.id}`} />
    <ErrorBanner error={opener.error} onDismiss={opener.clearError} />
    <div className="mt-auto flex items-center gap-2">
      <Button type="button" variant="outline" disabled={opener.pending} aria-label={t("projects.missing.locateLabel", { name: project.name })} onClick={() => void locate()}>
        <Icons.folder aria-hidden="true" />{opener.pending ? t("projects.open.opening") : t("projects.missing.locate")}
      </Button>
    </div>
    <div className="absolute top-3 right-3"><DeleteWorkspaceButton kind="project" id={project.id} projectId={project.id} name={project.name} iconOnly onDeleted={onDeleted} /></div>
  </div>;
}
