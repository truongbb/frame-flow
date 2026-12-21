import { createContext, useContext, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { NavLink, Outlet, Link, useLocation, useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { paths } from "@/app/paths";
import { Icon } from "@/lib/ui/Icon";
import { useCurrentProject } from "@/features/projects/project-store";
import { getSource } from "./api";
import "./workspace-repair.css";
import { BreadcrumbSlot, NavigationSlot } from "@/lib/ui/navigation-slot";
import { getBatch } from "@/features/jobs/api";

const ActionsSlot = createContext<HTMLElement | null>(null);

/** Renders a work area's primary actions in the workspace header, top right (next to the tabs). */
export function WorkspaceActions({ children }: { children: ReactNode }) {
  const slot = useContext(ActionsSlot);
  return slot ? createPortal(children, slot) : <div className="source-workspace-actions inline">{children}</div>;
}

/** One source, one location: each work area shares the same navigation. */
export function SourceLayout() {
  const { projectId = "", sourceId = "" } = useParams();
  // React reuses matching route components when only a parameter changes. Remount
  // the complete source subtree so a dirty draft/reference file cannot cross videos.
  return <SourceWorkspace key={`${projectId}:${sourceId}`} />;
}

function SourceWorkspace() {
  const { sourceId = "" } = useParams();
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const source = useResource(() => getSource(api, project.id, sourceId), [api, generation, project.id, sourceId]);
  const batchId = source.data?.source.batch_id;
  const batch = useResource(() => batchId ? getBatch(api, project.id, batchId) : Promise.resolve(null), [api, generation, project.id, batchId]);
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const location = useLocation();
  const approving = new URLSearchParams(location.search).get("view") === "approve";
  const onEditor = location.pathname === paths.editor(project.id, sourceId);
  const aiMode = !!source.data && source.data.effective_workflow_mode !== "manual";
  const parentSlot = useContext(NavigationSlot);
  const breadcrumbSlot = useContext(BreadcrumbSlot);
  const parentLink = <Link className="breadcrumb-parent" aria-label={batchId ? "Back to batch" : "Back to project"} title={batchId ? "Back to batch" : "Back to project"} to={batchId ? paths.batch(project.id, batchId) : paths.project(project.id)}><Icon name="chevron-left" size={16} /></Link>;
  return <div className="source-workspace">
    {breadcrumbSlot && batchId && createPortal(<><span aria-hidden="true">/</span><Link to={paths.batch(project.id, batchId)} title={batch.data?.batch.name || "Batch"}>{batch.data?.batch.name || "Batch"}</Link></>, breadcrumbSlot)}
    <div className="source-workspace-nav">
      {parentSlot ? createPortal(parentLink, parentSlot) : parentLink}
      <nav className="source-tabs" aria-label="Source work areas">
        <NavLink to={paths.setup(project.id, sourceId)}>Setup</NavLink>
        <NavLink to={paths.extraction(project.id, sourceId)}>Subtitle extraction</NavLink>
        {/* Editor and Duyệt share one route, told apart by ?view=approve: mark only one as current. */}
        <Link to={paths.editor(project.id, sourceId)} aria-current={onEditor && !approving ? "page" : undefined}>Editor</Link>
        {aiMode && <Link to={`${paths.editor(project.id, sourceId)}?view=approve`} aria-current={onEditor && approving ? "page" : undefined}>Duyệt</Link>}
        <NavLink to={paths.logs(project.id, sourceId)}>Logs</NavLink>
      </nav>
      <div className="source-workspace-actions" ref={setSlot} />
    </div>
    <ActionsSlot.Provider value={slot}>
      <div className="source-workspace-content"><Outlet /></div>
    </ActionsSlot.Provider>
  </div>;
}
