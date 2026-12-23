import { useEffect, useId, useState } from "react";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { Input } from "@/components/ui/input";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Pagination } from "@/lib/ui/Pagination";
import { usePageSize } from "@/lib/use-page-size";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { SourceCard } from "./SourceCard";
import { listSources } from "./api";

export function BatchSources({ projectId, batchId }: { projectId: string; batchId: string }) {
  const t = useT();
  const titleId = useId();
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
  return <section className="flex flex-col gap-4" aria-labelledby={titleId}>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 id={titleId} className="text-lg font-semibold text-text-strong">{t("batch.sources.title")}</h2>
      <div className="relative w-full max-w-xs">
        <Icons.search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted" />
        <Input className="pl-8" type="search" aria-label={t("batch.sources.search")} placeholder={t("batch.sources.searchPlaceholder")} value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
    </div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {res.loading && !res.data && <LoadingState label={t("batch.sources.loading")} />}
    {items.length > 0 && <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {items.map((s) => <SourceCard key={s.source.id} projectId={projectId} summary={s} onChanged={res.reloadAndGet} />)}
    </div>}
    {!res.loading && !res.error && items.length === 0 && (query
      ? <EmptyState icon={Icons.video} title={t("batch.sources.emptyMatching")} description={t("batch.sources.emptyMatchingHelp")} />
      : <EmptyState icon={Icons.video} title={t("batch.sources.empty")} />)}
    {total > 0 && <Pagination noun={t("batch.sources.noun")} page={page} pageSize={pageSize} total={total} onPage={setPage} onPageSize={(n) => { setPageSize(n); setPage(1); }} />}
  </section>;
}
