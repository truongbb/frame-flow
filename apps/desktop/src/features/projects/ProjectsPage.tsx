import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import type { Project } from "@/lib/api/types";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Icon } from "@/lib/ui/Icon";
import { WorkspaceIllustration } from "@/lib/ui/WorkspaceIllustration";
import { paths } from "@/app/paths";
import { listProjects } from "./api";
import { forgetRecentProject, recentProjectIds } from "./recent";
import { CreateProjectDialog } from "./CreateProjectDialog";
import { DeleteWorkspaceButton } from "./DeleteWorkspaceButton";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import "@/app/workspace-settings.css";

function ProjectRows({ projects, label, onDeleted }: { projects: Project[]; label: string; onDeleted(id: string): void }) {
  return <ul className="project-card-grid" aria-label={label}>
    {projects.map((p) => <li key={p.id}>
      <div className="project-card-shell">
        <Link className="project-card" to={paths.project(p.id)} aria-label={`Open ${p.name}`}>
          <span className="project-card-heading"><span className="folder-tile"><Icon name="folder" /></span><strong>{p.name}</strong></span>
          <span className="project-card-path" title={p.root_path}>{p.root_path}</span>
          <span className="project-card-action">Open project<Icon name="arrow" size={16} /></span>
        </Link>
        <div className="project-card-actions"><DeleteWorkspaceButton kind="project" id={p.id} projectId={p.id} name={p.name} iconOnly onDeleted={() => onDeleted(p.id)} /></div>
      </div>
    </li>)}
  </ul>;
}

export function ProjectsPage() {
  const [params] = useSearchParams();
  const view = params.get("view");
  const api = useApi();
  const generation = useGeneration();
  const engine = useSyncOptional();
  const activity = view === "downloading" || view === "rendering" ? view : null;
  const res = useResource(async () => ({ items: await listProjects(api, activity), activity }), [api, generation, activity]);
  // A retained response belongs to its original filter until the replacement request resolves.
  const loaded = res.data?.activity === activity ? res.data : undefined;
  const [creating, setCreating] = useState(false);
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
  const matches = (p: Project) => `${p.name} ${p.root_path}`.toLocaleLowerCase().includes(query.toLocaleLowerCase());
  const recent = recentIds.map((id) => byId.get(id)).filter((p): p is Project => !!p && matches(p));
  const recentSet = new Set(recent.map((p) => p.id));
  const rest = projects.filter((p) => view !== "recent" && !recentSet.has(p.id) && matches(p)).sort((a, b) => a.name.localeCompare(b.name));
  return <>
    <div className="page-heading">
      <div><h1>Projects</h1><p>{activity ? `${activity === "downloading" ? "Downloading videos" : "Rendering videos"} — active projects` : "One place for every video, from first frame to final export."}</p></div>
      <button className="button primary" onClick={() => setCreating(true)}><Icon name="plus" size={18} />New project</button>
    </div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {activity && projects.length === 0 && !res.loading && !res.error && <div className="empty-state"><h3>{activity === "downloading" ? "No active downloads" : "No active renders"}</h3><p>{activity === "downloading" ? "Projects with queued or running downloads will appear here." : "Projects with queued or running renders will appear here."}</p></div>}
    {!activity && projects.length === 0 && !res.loading && !res.error && <section className="welcome-panel" aria-labelledby="welcome-title">
      <div className="welcome-copy"><span className="small-label">MADE FOR YOUR WORKFLOW</span><h2 id="welcome-title">Start with a place<br />for your next idea.</h2>
        <p>A project keeps your source videos, working files, and outputs together in a folder you own.</p>
        <button className="text-button" onClick={() => setCreating(true)}>Start a project <Icon name="arrow" size={17} /></button></div>
      <WorkspaceIllustration />
    </section>}
    {projects.length > 0 && <div className="library-toolbar"><div className="section-title">Project library <span>{projects.length}</span></div>
      <label className="search-field"><Icon name="search" size={17} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search projects" aria-label="Search projects" /></label></div>}
    {res.loading && projects.length === 0 && <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Opening your library</h3></div>}
    {recent.length > 0 && <section className="project-section" aria-labelledby="recent-title"><h2 id="recent-title" className="section-heading">Recent</h2><ProjectRows projects={recent} label="Recent" onDeleted={(id) => { forgetRecentProject(id); void res.reload(); }} /></section>}
    {rest.length > 0 && <section className="project-section" aria-labelledby="all-title"><h2 id="all-title" className="section-heading">All projects</h2><ProjectRows projects={rest} label="All projects" onDeleted={(id) => { forgetRecentProject(id); void res.reload(); }} /></section>}
    {creating && <CreateProjectDialog onClose={() => setCreating(false)} />}
  </>;
}
