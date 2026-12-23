import { useEffect, useId, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Pagination } from "@/lib/ui/Pagination";
import { PageHeader } from "@/components/app/PageHeader";
import { Field } from "@/components/app/Field";
import { NativeSelect } from "@/components/app/NativeSelect";
import { StatusBadge } from "@/components/app/StatusBadge";
import { EmptyState } from "@/components/app/EmptyState";
import { LoadingState } from "@/components/app/LoadingState";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useLocale, useT } from "@/i18n";
import { formatUtc } from "@/i18n/format";
import { useCurrentProject } from "@/features/projects/project-store";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { BATCH_STATUSES, batchStatusLabel, batchStatusTone } from "@/features/jobs/status-tones";
import { usePageSize } from "@/lib/use-page-size";
import { listBatches } from "./api";
import { DeleteWorkspaceButton } from "@/features/projects/DeleteWorkspaceButton";
import { forgetRecentProject } from "@/features/projects/recent";

const TH = "px-3 py-2 text-left font-medium text-muted";
const TH_NUM = "px-3 py-2 text-right font-medium text-muted";
const TD = "px-3 py-2 align-middle";
const TD_NUM = "px-3 py-2 text-right align-middle tabular-nums";

export function LibraryPage() {
  const t = useT();
  const { locale } = useLocale();
  const number = useMemo(() => new Intl.NumberFormat(locale), [locale]);
  const searchId = useId();
  const statusId = useId();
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
    // Only a changed search resets the page; otherwise this timer would undo a page change made right after mount.
    if (search === query) return;
    const timer = setTimeout(() => { setQuery(search); setPage(1); }, 250);
    return () => clearTimeout(timer);
  }, [search, query]);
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
  const untitled = t("library.table.untitled");
  return <div className="flex flex-col gap-6">
    <div className="flex flex-col gap-1">
      <PageHeader
        back={{ to: "/", label: t("library.header.back") }}
        title={project.name}
        actions={<>
          <Button variant="outline" onClick={() => void native.revealInFolder(project.id, "").catch(() => undefined)}>
            <Icons.folder aria-hidden="true" />{t("library.header.folder")}
          </Button>
          <DeleteWorkspaceButton kind="project" id={project.id} projectId={project.id} name={project.name} onDeleted={() => { forgetRecentProject(project.id); navigate(paths.projects); }} />
          <Button asChild size="lg"><Link to={paths.newBatch(project.id)}><Icons.add aria-hidden="true" />{t("library.header.newBatch")}</Link></Button>
        </>}
      />
      {/* PageHeader's description neither truncates nor takes a title, so the folder path sits under it, aligned with the title. */}
      <p className="truncate pl-11 text-base text-muted" title={project.root_path}>{project.root_path}</p>
    </div>
    <section className="flex flex-col gap-4" aria-label={t("library.table.title")}>
      <form className="flex flex-wrap items-end gap-3" role="search" aria-label={t("library.filters.find")} onSubmit={(e) => { e.preventDefault(); setQuery(search); setPage(1); }}>
        <div className="min-w-48 flex-1">
          <Field label={t("library.filters.name")} htmlFor={searchId}>
            <div className="relative">
              <Icons.search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted" />
              <Input id={searchId} className="pl-8" aria-label={t("library.filters.search")} placeholder={t("library.filters.placeholder")} value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
          </Field>
        </div>
        <div className="w-48">
          <Field label={t("library.filters.status")} htmlFor={statusId}>
            <NativeSelect id={statusId} aria-label={t("library.filters.byStatus")} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
              <option value="">{t("library.filters.all")}</option>
              {BATCH_STATUSES.map((s) => <option key={s} value={s}>{batchStatusLabel(s)}</option>)}
            </NativeSelect>
          </Field>
        </div>
        <Button type="button" variant="outline" disabled={!filtered && search === ""}
          onClick={() => { setSearch(""); setQuery(""); setStatus(""); setPage(1); }}>{t("library.filters.clear")}</Button>
      </form>
      <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
      <div className="overflow-x-auto rounded-lg border border-border bg-surface">
        <table className="w-full border-collapse text-sm">
          <thead className="border-b border-border bg-surface-2">
            <tr>
              <th scope="col" className={TH}>{t("library.table.batch")}</th>
              <th scope="col" className={TH}>{t("library.table.status")}</th>
              <th scope="col" className={TH_NUM}>{t("library.table.videos")}</th>
              <th scope="col" className={TH_NUM}>{t("library.table.done")}</th>
              <th scope="col" className={TH_NUM}>{t("library.table.failed")}</th>
              <th scope="col" className={TH}>{t("library.table.created")}</th>
              <th scope="col" className={TH_NUM}>{t("library.table.actions")}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((b) => <tr key={b.id} className="border-b border-border last:border-b-0 hover:bg-surface-2">
              <td className={TD}>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <Link className="font-medium text-text-strong hover:text-accent-strong hover:underline" to={paths.batch(project.id, b.id)}>{b.name || untitled}</Link>
                  {b.applied_preset?.name && <small className="text-xs text-muted">{t("library.table.preset", { name: b.applied_preset.name })}</small>}
                </div>
              </td>
              <td className={TD}><StatusBadge tone={batchStatusTone(b.status)}>{batchStatusLabel(b.status)}</StatusBadge></td>
              <td className={TD_NUM}>{number.format(b.input_count)}</td>
              <td className={TD_NUM}>{number.format(b.completed_count)}</td>
              <td className={TD_NUM}>{number.format(b.failed_count)}</td>
              <td className={`${TD} whitespace-nowrap text-muted`}>{formatUtc(b.created_at, locale)}</td>
              <td className={`${TD} text-right`}><DeleteWorkspaceButton kind="batch" id={b.id} projectId={project.id} name={b.name || untitled} iconOnly onDeleted={() => { setPage(1); void res.reload(); }} /></td>
            </tr>)}
            {items.length === 0 && !(res.error && !res.loading) && <tr><td colSpan={7}>
              {res.loading ? <LoadingState label={t("library.table.loading")} />
                : filtered ? <EmptyState icon={Icons.video} title={t("library.table.emptyFiltered")} description={t("library.table.emptyFilteredHelp")} />
                  : <EmptyState icon={Icons.video} title={t("library.table.empty")} description={t("library.table.emptyHelp")} />}
            </td></tr>}
          </tbody>
        </table>
      </div>
      <Pagination noun={t("library.pager.noun")} page={page} pageSize={pageSize} total={total} disabled={res.loading && !res.data}
        onPage={setPage} onPageSize={(n) => { setPageSize(n); setPage(1); }} />
    </section>
  </div>;
}
