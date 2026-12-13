import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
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

function ProjectRows({ projects, label }: { projects: Project[]; label: string }) {
  return <ul className="project-list" aria-label={label}>
    {projects.map((p) => <li key={p.id} className="project-row">
      <span className="project-name"><span className="folder-tile"><Icon name="folder" /></span><strong>{p.name}</strong></span>
      <span className="project-path" title={p.root_path}>{p.root_path}</span>
      <Link className="button secondary" to={paths.project(p.id)} aria-label={`Open ${p.name}`}>Open</Link>
    </li>)}
  </ul>;
}

export function ProjectsPage() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listProjects(api), [api, generation]);
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");
  const projects = useMemo(() => res.data ?? [], [res.data]);
  const recentIds = useMemo(() => {
    if (!res.data) return recentProjectIds();
    const known = new Set(res.data.map((p) => p.id));
    return recentProjectIds().filter((id) => known.has(id));
  }, [res.data]);
  useEffect(() => {
    if (!res.data) return;
    const known = new Set(res.data.map((p) => p.id));
    for (const id of recentProjectIds()) if (!known.has(id)) forgetRecentProject(id);
  }, [res.data]);
  const byId = new Map(projects.map((p) => [p.id, p]));
  const matches = (p: Project) => `${p.name} ${p.root_path}`.toLocaleLowerCase().includes(query.toLocaleLowerCase());
  const recent = recentIds.map((id) => byId.get(id)).filter((p): p is Project => !!p && matches(p));
  const recentSet = new Set(recent.map((p) => p.id));
  const rest = projects.filter((p) => !recentSet.has(p.id) && matches(p)).sort((a, b) => a.name.localeCompare(b.name));
  return <>
    <div className="page-heading">
      <div><div className="eyebrow">YOUR CREATIVE SPACE</div><h1>Projects</h1><p>One place for every video, from first frame to final export.</p></div>
      <button className="button primary" onClick={() => setCreating(true)}><Icon name="plus" size={18} />New project</button>
    </div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {projects.length === 0 && !res.loading && <section className="welcome-panel" aria-labelledby="welcome-title">
      <div className="welcome-copy"><span className="small-label">MADE FOR YOUR WORKFLOW</span><h2 id="welcome-title">Start with a place<br />for your next idea.</h2>
        <p>A project keeps your source videos, working files, and outputs together in a folder you own.</p>
        <button className="text-button" onClick={() => setCreating(true)}>Start a project <Icon name="arrow" size={17} /></button></div>
      <WorkspaceIllustration />
    </section>}
    {projects.length > 0 && <div className="library-toolbar"><div className="section-title">Project library <span>{projects.length}</span></div>
      <label className="search-field"><Icon name="search" size={17} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search projects" aria-label="Search projects" /></label></div>}
    {res.loading && projects.length === 0 && <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Opening your library</h3></div>}
    {recent.length > 0 && <section className="project-section" aria-labelledby="recent-title"><h2 id="recent-title" className="section-heading">Recent</h2><div className="library"><ProjectRows projects={recent} label="Recent" /></div></section>}
    {rest.length > 0 && <section className="project-section" aria-labelledby="all-title"><h2 id="all-title" className="section-heading">All projects</h2><div className="library"><ProjectRows projects={rest} label="All projects" /></div></section>}
    {creating && <CreateProjectDialog onClose={() => setCreating(false)} />}
  </>;
}
