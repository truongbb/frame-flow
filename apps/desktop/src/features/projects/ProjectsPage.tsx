import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { WorkspaceIllustration } from "@/lib/ui/WorkspaceIllustration";
import { paths } from "@/app/paths";
import { PageHeader } from "@/components/app/PageHeader";
import { EmptyState } from "@/components/app/EmptyState";
import { LoadingState } from "@/components/app/LoadingState";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useLocale, useT } from "@/i18n";
import { listProjects, type ProjectView } from "./api";
import { forgetRecentProject, recentProjectIds } from "./recent";
import { CreateProjectDialog } from "./CreateProjectDialog";
import { DeleteWorkspaceButton } from "./DeleteWorkspaceButton";
import { IconButton } from "@/components/app/IconButton";
import { MissingProjectCard } from "./MissingProjectCard";
import { MoveProjectDialog } from "./MoveProjectDialog";
import { useOpenProjects } from "./use-open-project";
import { OpeningProjectCard } from "./OpeningProjectCard";
import { ProjectCardSummary } from "./ProjectCardSummary";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";

function ProjectRows({ projects, label, recap = false, onDeleted, onMove, onLocated }: { projects: ProjectView[]; label: string; recap?: boolean; onDeleted(id: string): void; onMove(project: ProjectView): void; onLocated(project: ProjectView): void | Promise<void> }) {
  const t = useT();
  return <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-2 xl:grid-cols-3" aria-label={label}>
    {projects.map((p) => p.available === false
      ? <li key={p.id} className="group relative"><MissingProjectCard project={p} onLocated={onLocated} onDeleted={() => onDeleted(p.id)} /></li>
      : <li key={p.id} className="group relative">
      <Link
        className="flex h-full flex-col gap-3 rounded-lg border border-border bg-surface p-4 transition-colors outline-none hover:border-accent-border-strong hover:bg-accent-tint focus-visible:ring-2 focus-visible:ring-accent/40"
        to={recap ? paths.recap(p.id) : paths.project(p.id)}
        aria-label={t("projects.list.open", { name: p.name })}
        aria-describedby={`project-summary-${p.id}`}
      >
        <span className="flex min-w-0 items-center gap-3 pr-16">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-accent-tint text-accent-strong"><Icons.folder aria-hidden="true" className="size-4" /></span>
          <strong className="truncate text-md font-semibold text-text-strong">{p.name}</strong>
        </span>
        <span className="truncate text-sm text-muted" title={p.root_path}>{p.root_path}</span>
        {p.moving && <span><StatusBadge tone="info">{t("projects.move.badge")}</StatusBadge></span>}
        <ProjectCardSummary projectId={p.id} id={`project-summary-${p.id}`} />
        <span className="mt-auto inline-flex items-center gap-1.5 text-sm font-medium text-accent-strong">{t("projects.list.openAction")}<Icons.open aria-hidden="true" className="size-4" /></span>
      </Link>
      <div className="absolute top-3 right-3 flex items-center gap-1">
        <IconButton icon={Icons.moveFolder} label={t("projects.move.label", { name: p.name })} size="sm" disabled={p.moving === true} disabledReason={p.moving ? t("projects.move.alreadyMoving") : null} onClick={() => onMove(p)} />
        <DeleteWorkspaceButton kind="project" id={p.id} projectId={p.id} name={p.name} iconOnly onDeleted={() => onDeleted(p.id)} />
      </div>
    </li>)}
  </ul>;
}

export function ProjectsPage() {
  const t = useT();
  const { locale } = useLocale();
  const [params] = useSearchParams();
  const recap = params.get("workflow") === "recap";
  const view = recap ? null : params.get("view");
  const api = useApi();
  const generation = useGeneration();
  const capabilities = useResource(() => recap ? api.get<{ ai_recap_studio?: boolean }>("/capabilities") : Promise.resolve(null), [api, generation, recap]);
  const engine = useSyncOptional();
  const activity = view === "downloading" || view === "rendering" ? view : null;
  const res = useResource(async () => ({ items: await listProjects(api, activity), activity }), [api, generation, activity]);
  // A retained response belongs to its original filter until the replacement request resolves.
  const loaded = res.data?.activity === activity ? res.data : undefined;
  const [creating, setCreating] = useState(false);
  const [moving, setMoving] = useState<ProjectView | null>(null);
  const [query, setQuery] = useState("");
  const projects = useMemo(() => loaded?.items ?? [], [loaded]);
  const recentIds = useMemo(() => {
    if (!loaded) return recentProjectIds();
    const known = new Set(loaded.items.map((p) => p.id));
    return recentProjectIds().filter((id) => known.has(id));
  }, [loaded]);
  useEffect(() => {
    if (!loaded || loaded.activity !== null) return;
    const known = new Set(loaded.items.map((p) => p.id));
    for (const id of recentProjectIds()) if (!known.has(id)) forgetRecentProject(id);
  }, [loaded]);
  const reload = res.reload;
  useEffect(() => {
    if (!engine || !activity) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const offEvents = engine.onJobEvent((e) => {
      if (!e.project_id) return;
      if (!JOB_TERMINAL_OR_REVIEW.has(e.state) && (e.event_type !== "state_changed" || (e.state !== "queued" && e.state !== "running"))) return;
      clearTimeout(timer);
      timer = setTimeout(() => { void reload(); }, 200);
    });
    const offStatus = engine.onStatus((state) => { if (state === "live") void reload(); });
    return () => { offEvents(); offStatus(); clearTimeout(timer); };
  }, [engine, activity, reload]);
  const byId = new Map(projects.map((p) => [p.id, p]));
  const matches = (p: ProjectView) => `${p.name} ${p.root_path}`.toLocaleLowerCase().includes(query.toLocaleLowerCase());
  const recent = recentIds.map((id) => byId.get(id)).filter((p): p is ProjectView => !!p && matches(p));
  const recentSet = new Set(recent.map((p) => p.id));
  const rest = projects.filter((p) => view !== "recent" && !recentSet.has(p.id) && matches(p)).sort((a, b) => a.name.localeCompare(b.name));
  const onDeleted = (id: string) => { forgetRecentProject(id); void res.reload(); };
  // Opening or locating never navigates: with several opens at once the user picks the card they want.
  const openedProject = (project: ProjectView, messageKey: "projects.open.done" | "projects.open.located") => {
    notify(t(messageKey, { name: project.name }), "success");
    return reload();
  };
  const opener = useOpenProjects((project) => openedProject(project, "projects.open.done"));
  // A placeholder gives way as soon as the real card is in the list.
  const placeholders = opener.opens.filter((o) => !(o.projectId && byId.has(o.projectId)));
  const showEmpty = projects.length === 0 && !res.loading && !res.error && placeholders.length === 0;
  if (recap && (capabilities.loading || capabilities.error || !capabilities.data?.ai_recap_studio)) return <div className="flex flex-col gap-4">
    <PageHeader title={t("nav.videoRecaptions")} description={t("projects.list.recapDescription")} />
    <ErrorBanner error={capabilities.error} onRetry={() => void capabilities.reload()} />
    {capabilities.loading ? <LoadingState label={t("common.loading")} /> : !capabilities.error && <p className="text-sm text-muted">{t("projects.list.recapUnavailable")}</p>}
  </div>;
  return <div className="flex flex-col gap-6">
    <PageHeader
      title={t(recap ? "nav.videoRecaptions" : "projects.list.title")}
      description={recap ? t("projects.list.recapDescription") : activity === "downloading" ? t("projects.list.activityDownloading") : activity === "rendering" ? t("projects.list.activityRendering") : t("projects.list.description")}
      actions={<>
        <Button size="lg" variant="outline" onClick={() => void opener.open()}><Icons.folder aria-hidden="true" />{t("projects.open.button")}</Button>
        <Button size="lg" onClick={() => setCreating(true)}><Icons.add aria-hidden="true" />{t("projects.list.new")}</Button>
      </>}
    />
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {activity && showEmpty && (activity === "downloading"
      ? <EmptyState icon={Icons.download} title={t("projects.list.noDownloadsTitle")} description={t("projects.list.noDownloadsText")} />
      : <EmptyState icon={Icons.render} title={t("projects.list.noRendersTitle")} description={t("projects.list.noRendersText")} />)}
    {!activity && showEmpty && <section className="flex flex-col items-center gap-6 rounded-lg border border-border bg-surface p-8 md:flex-row md:justify-between" aria-labelledby="welcome-title">
      <div className="flex max-w-md flex-col items-start gap-3">
        <span className="text-xs font-semibold tracking-widest text-accent-strong">{t("projects.welcome.eyebrow")}</span>
        <h2 id="welcome-title" className="text-2xl font-semibold text-text-strong">{t("projects.welcome.title")}</h2>
        <p className="text-base text-muted">{t("projects.welcome.text")}</p>
        <Button variant="link" className="px-0" onClick={() => setCreating(true)}>{t("projects.welcome.start")}<Icons.open aria-hidden="true" /></Button>
      </div>
      <WorkspaceIllustration />
    </section>}
    {projects.length > 0 && <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-2">
        <h2 className="text-lg font-semibold text-text-strong">{t("projects.list.library")}</h2>
        <StatusBadge tone="neutral">{new Intl.NumberFormat(locale).format(projects.length)}</StatusBadge>
      </div>
      <div className="relative w-full max-w-xs">
        <Icons.search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted" />
        <Input className="pl-8" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("projects.list.search")} aria-label={t("projects.list.search")} />
      </div>
    </div>}
    {res.loading && projects.length === 0 && placeholders.length === 0 && <LoadingState label={t("projects.list.loading")} />}
    {placeholders.length > 0 && <ul className="m-0 grid list-none grid-cols-1 gap-3 p-0 sm:grid-cols-2 xl:grid-cols-3" aria-label={t("projects.open.listLabel")}>
      {placeholders.map((o) => <li key={o.id} className="relative"><OpeningProjectCard open={o} onDismiss={() => opener.dismiss(o.id)} /></li>)}
    </ul>}
    {recent.length > 0 && <section className="flex flex-col gap-3" aria-labelledby="recent-title">
      <h3 id="recent-title" className="text-md font-semibold text-text-strong">{t("projects.list.recent")}</h3>
      <ProjectRows projects={recent} recap={recap} label={t("projects.list.recent")} onDeleted={onDeleted} onMove={setMoving} onLocated={(project) => openedProject(project, "projects.open.located")} />
    </section>}
    {rest.length > 0 && <section className="flex flex-col gap-3" aria-labelledby="all-title">
      <h3 id="all-title" className="text-md font-semibold text-text-strong">{t("projects.list.all")}</h3>
      <ProjectRows projects={rest} recap={recap} label={t("projects.list.all")} onDeleted={onDeleted} onMove={setMoving} onLocated={(project) => openedProject(project, "projects.open.located")} />
    </section>}
    {creating && <CreateProjectDialog recap={recap} onClose={() => setCreating(false)} />}
    {moving && <MoveProjectDialog project={moving} onClose={() => setMoving(null)} onMoved={() => void reload()} />}
  </div>;
}
