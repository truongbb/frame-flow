import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Icon } from "@/lib/ui/Icon";
import { Pagination } from "@/lib/ui/Pagination";
import { formatUtc } from "@/lib/format";
import { useCurrentProject } from "@/features/projects/project-store";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { BATCH_STATUSES, batchStatusLabel, batchStatusTone } from "@/features/jobs/status-tones";
import { usePageSize } from "@/lib/use-page-size";
import { listBatches } from "./api";
import { DeleteWorkspaceButton } from "@/features/projects/DeleteWorkspaceButton";
import { forgetRecentProject } from "@/features/projects/recent";
import "./library-repair.css";

export function LibraryPage() {
  const project = useCurrentProject();
  const navigate = useNavigate();
  const api = useApi();
  const generation = useGeneration();
  const native = useNative();
  const engine = useSyncOptional();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = usePageSize("batches", 20);
  const res = useResource(
    () => listBatches(api, project.id, { offset: (page - 1) * pageSize, limit: pageSize, search: query, status: status || null }),
    [api, project.id, generation, page, pageSize, query, status],
  );
  useEffect(() => {
    const timer = setTimeout(() => { setQuery(search); setPage(1); }, 250);
    return () => clearTimeout(timer);
  }, [search]);
  const reload = res.reload;
  useEffect(() => {
    if (!engine) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const off = engine.onJobEvent((e) => {
      if (e.project_id !== project.id) return;
      clearTimeout(timer); timer = setTimeout(() => { void reload(); }, 500);
    });
    return () => { off(); clearTimeout(timer); };
  }, [engine, project.id, reload]);
  const total = res.data?.total ?? 0;
  const items = res.data?.items ?? [];
  const filtered = query !== "" || status !== "";
  return <>
    <Link className="back-button text-link" to="/">← Projects</Link>
    <div className="page-heading"><div><h1>{project.name}</h1><p className="project-root">{project.root_path}</p></div>
      <div className="heading-actions"><button className="button secondary" onClick={() => void native.revealInFolder(project.id, "").catch(() => undefined)}><Icon name="folder" size={16} />Project folder</button>
        <DeleteWorkspaceButton kind="project" id={project.id} projectId={project.id} name={project.name} onDeleted={() => { forgetRecentProject(project.id); navigate(paths.projects); }} />
        <Link className="button primary" to={paths.newBatch(project.id)}><Icon name="plus" size={16} />New batch</Link></div></div>
    <section aria-label="Batches">
      <form className="filter-bar" role="search" aria-label="Find batches" onSubmit={(e) => { e.preventDefault(); setQuery(search); setPage(1); }}>
        <label className="filter-field grow"><span>Batch name</span>
          <span className="search-input"><Icon name="search" size={16} /><input aria-label="Search batches" placeholder="Search by name" value={search} onChange={(e) => setSearch(e.target.value)} /></span>
        </label>
        <label className="filter-field"><span>Status</span>
          <select className="form-input" aria-label="Filter by status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">All statuses</option>
            {BATCH_STATUSES.map((s) => <option key={s} value={s}>{batchStatusLabel(s)}</option>)}
          </select>
        </label>
        <div className="filter-actions"><button type="button" className="button secondary" disabled={!filtered && search === ""}
          onClick={() => { setSearch(""); setQuery(""); setStatus(""); setPage(1); }}>Clear filters</button></div>
      </form>
      <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
      <div className="data-table-wrap"><table className="data-table">
        <thead><tr><th>Batch</th><th>Status</th><th className="num">Videos</th><th className="num">Done</th><th className="num">Failed</th><th>Created</th><th>Actions</th></tr></thead>
        <tbody>
          {items.map((b) => <tr key={b.id}>
            <td><div className="cell-title"><Link to={paths.batch(project.id, b.id)}>{b.name || "Untitled batch"}</Link>{b.applied_preset?.name && <small>Preset: {b.applied_preset.name}</small>}</div></td>
            <td><span className={`tone-pill tone-${batchStatusTone(b.status)}`}>{batchStatusLabel(b.status)}</span></td>
            <td className="num">{b.input_count}</td><td className="num">{b.completed_count}</td><td className="num">{b.failed_count}</td>
            <td className="cell-muted">{formatUtc(b.created_at)}</td>
            <td><DeleteWorkspaceButton kind="batch" id={b.id} projectId={project.id} name={b.name || "Untitled batch"} onDeleted={() => { setPage(1); void res.reload(); }} /></td>
          </tr>)}
          {items.length === 0 && <tr><td colSpan={7} className="table-state">
            {res.loading ? <span role="status">Loading batches…</span>
              : res.error ? null
                : filtered ? <><strong>No matching batches</strong>Try another name or status.</>
                  : <><strong>No batches yet</strong>Create a batch to add and organize your videos.</>}
          </td></tr>}
        </tbody>
      </table></div>
      <Pagination noun="batches" page={page} pageSize={pageSize} total={total} disabled={res.loading && !res.data}
        onPage={setPage} onPageSize={(n) => { setPageSize(n); setPage(1); }} />
    </section>
  </>;
}
