import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import type { SourcePage, SourceSummaryModel } from "@/lib/api/types";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Icon } from "@/lib/ui/Icon";
import { useCurrentProject } from "@/features/projects/project-store";
import { JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import { useBatch, useSyncOptional } from "@/features/jobs/sync-context";
import { listSources } from "./api";
import { SourceCard } from "./SourceCard";

const BATCH_STATUS: Record<string, string> = { created: "Created", running: "Running", needs_review: "Needs review", completed: "Completed", failed: "Failed", cancelled: "Cancelled" };

function BatchRow({ projectId, batchId, index }: { projectId: string; batchId: string; index: number }) {
  const entry = useBatch(batchId);
  const b = entry?.view.batch;
  return <li className="batch-row">
    <Link to={paths.batch(projectId, batchId)} className="batch-link">Batch {index + 1}{b?.applied_preset?.name ? ` · ${b.applied_preset.name}` : ""}</Link>
    <span className="batch-status">{b ? BATCH_STATUS[b.status] ?? b.status : "Loading…"}</span>
    <span className="batch-count">{b ? `${b.completed_count + b.failed_count} of ${b.input_count} done` : ""}</span>
  </li>;
}

/** Loads `pageCount` pages in order, following next_cursor. */
async function loadPages(load: (cursor: string | null) => Promise<SourcePage>, pageCount: number): Promise<SourcePage[]> {
  const pages: SourcePage[] = [];
  let cursor: string | null = null;
  for (let i = 0; i < pageCount; i++) {
    const page = await load(cursor);
    pages.push(page);
    cursor = page.next_cursor;
    if (!cursor) break;
  }
  return pages;
}

export function LibraryPage() {
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const native = useNative();
  const engine = useSyncOptional();
  const [pageCount, setPageCount] = useState(1);
  const [extra, setExtra] = useState<SourcePage[]>([]);
  const res = useResource(() => loadPages((cursor) => listSources(api, project.id, { cursor }), pageCount), [api, project.id, generation, pageCount]);
  const pages = useMemo(() => [...(res.data ?? []), ...extra], [res.data, extra]);
  const items: SourceSummaryModel[] = useMemo(() => pages.flatMap((p) => p.items), [pages]);
  const nextCursor = pages.length > 0 ? pages[pages.length - 1].next_cursor : null;
  const [loadingMore, setLoadingMore] = useState(false);

  async function loadMore() {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    try {
      const page = await listSources(api, project.id, { cursor: nextCursor });
      setExtra((e) => [...e, page]);
    } catch { /* surfaced on the next reload */ }
    finally { setLoadingMore(false); }
  }

  // Reload every loaded page 500 ms after a terminal/review event for a visible source's current job or render.
  const visibleJobs = useRef(new Set<string>());
  useEffect(() => {
    visibleJobs.current = new Set(items.flatMap((s) => [s.current_job?.id, s.latest_render?.job_id, s.review.job_id].filter((x): x is string => !!x)));
  }, [items]);
  const reloadRef = useRef<() => void>(() => undefined);
  useEffect(() => {
    reloadRef.current = () => {
      const total = (res.data?.length ?? 0) + extra.length;
      setExtra([]);
      if (total === pageCount) void res.reload(); else setPageCount(Math.max(1, total));
    };
  });
  useEffect(() => {
    if (!engine) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const off = engine.onJobEvent((e) => {
      if (!JOB_TERMINAL_OR_REVIEW.has(e.state) || !visibleJobs.current.has(e.job_id)) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => { timer = null; reloadRef.current(); }, 500);
    });
    return () => { off(); if (timer) clearTimeout(timer); };
  }, [engine]);

  const batchIds = useMemo(() => [...new Set(items.map((s) => s.source.batch_id).filter((b): b is string => !!b))], [items]);
  return <>
    <div className="page-heading">
      <div><div className="eyebrow">PROJECT</div><h1>{project.name}</h1><p className="project-root">{project.root_path}</p></div>
      <div className="heading-actions">
        <button type="button" className="button secondary" onClick={() => void native.revealInFolder(project.id, "").catch(() => undefined)}><Icon name="folder" size={16} />Open project folder</button>
        <Link className="button primary" to={paths.newBatch(project.id)}><Icon name="plus" size={16} />New batch</Link>
      </div>
    </div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {batchIds.length > 0 && <section className="panel" aria-labelledby="batches-title"><h2 id="batches-title" className="section-heading">Batches</h2>
      <ul className="batch-list">{batchIds.map((id, i) => <BatchRow key={id} projectId={project.id} batchId={id} index={i} />)}</ul></section>}
    <section aria-labelledby="sources-title" className="sources-section">
      <h2 id="sources-title" className="section-heading">Sources <span className="count">{items.length}</span></h2>
      {res.loading && items.length === 0 && <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Loading sources…</h3></div>}
      {!res.loading && items.length === 0 && !res.error && <div className="empty-state"><h3>No videos yet</h3><p>Paste Bilibili or Douyin links, or add video files, to start a batch.</p><Link className="button primary" to={paths.newBatch(project.id)}>New batch</Link></div>}
      <div className="source-grid">{items.map((s) => <SourceCard key={s.source.id} projectId={project.id} summary={s} />)}</div>
      {nextCursor && <div className="load-more"><button type="button" className="button secondary" disabled={loadingMore} onClick={() => void loadMore()}>Load more</button></div>}
    </section>
  </>;
}
