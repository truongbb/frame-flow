import { useEffect, useState } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Icon } from "@/lib/ui/Icon";
import { Pagination } from "@/lib/ui/Pagination";
import { usePageSize } from "@/lib/use-page-size";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { SourceCard } from "./SourceCard";
import { listSources } from "./api";

export function BatchSources({ projectId, batchId }: { projectId: string; batchId: string }) {
  const api = useApi(); const generation = useGeneration(); const engine = useSyncOptional();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = usePageSize("batchVideos", 24);
  const res = useResource(() => listSources(api, projectId, { batchId, offset: (page - 1) * pageSize, limit: pageSize, search: query }),
    [api, generation, projectId, batchId, page, pageSize, query]);
  useEffect(() => {
    const timer = setTimeout(() => { setQuery(search); setPage(1); }, 250);
    return () => clearTimeout(timer);
  }, [search]);
  const reload = res.reload;
  useEffect(() => {
    // Source cards also need fresh summaries when a different sidecar owns
    // the queue, or a websocket event was missed during route navigation.
    const timer = setInterval(() => { void reload(); }, 15_000);
    return () => clearInterval(timer);
  }, [reload]);
  useEffect(() => {
    if (!engine) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const off = engine.onJobEvent((e) => {
      if (e.batch_id !== batchId) return;
      clearTimeout(timer); timer = setTimeout(() => { void reload(); }, 500);
    });
    return () => { off(); clearTimeout(timer); };
  }, [engine, batchId, reload]);
  const total = res.data?.total ?? 0;
  const items = res.data?.items ?? [];
  return <section className="sources-section" aria-labelledby="sources-title">
    <div className="section-toolbar"><h2 id="sources-title" className="section-title">Videos</h2>
      <label className="search-input compact"><Icon name="search" size={16} /><input aria-label="Search videos in this batch" placeholder="Search videos" value={search} onChange={(e) => setSearch(e.target.value)} /></label></div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {res.loading && !res.data && <p className="muted" role="status">Loading videos…</p>}
    <div className="source-grid">{items.map((s) => <SourceCard key={s.source.id} projectId={projectId} summary={s} onChanged={res.reloadAndGet} />)}</div>
    {!res.loading && !res.error && items.length === 0 && <div className="empty-state"><h3>{query ? "No matching videos" : "No videos in this batch"}</h3>{query && <p>Try another title.</p>}</div>}
    {total > 0 && <Pagination noun="videos" page={page} pageSize={pageSize} total={total} onPage={setPage} onPageSize={(n) => { setPageSize(n); setPage(1); }} />}
  </section>;
}
