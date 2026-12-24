import { useEffect } from "react";
import { Icons } from "@/components/app/icons";
import { StatusBadge } from "@/components/app/StatusBadge";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { useLocale, useT } from "@/i18n";
import { formatUtc } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { getProjectSummary } from "./api";

/** A project's size, export progress and what its videos are doing. Shows nothing while it is unknown. */
export function ProjectCardSummary({ projectId, id }: { projectId: string; id: string }) {
  const t = useT();
  const { locale } = useLocale();
  const api = useApi();
  const generation = useGeneration();
  const engine = useSyncOptional();
  const { data, reload } = useResource(() => getProjectSummary(api, projectId), [api, generation, projectId]);
  useEffect(() => {
    if (!engine) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const offEvents = engine.onJobEvent((e) => {
      if (e.project_id !== projectId || e.event_type !== "state_changed") return;
      clearTimeout(timer);
      timer = setTimeout(() => { void reload(); }, 300);
    });
    const offStatus = engine.onStatus((state) => { if (state === "live") void reload(); });
    return () => { offEvents(); offStatus(); clearTimeout(timer); };
  }, [engine, projectId, reload]);
  if (!data) return <span id={id} className="min-h-14" />;
  const badges = data.running_count + data.attention_count + data.failed_count > 0;
  return <span id={id} className="flex min-h-14 flex-col gap-2 text-sm text-muted">
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span className="inline-flex items-center gap-1.5"><Icons.library aria-hidden="true" className="size-3.5" />{t.plural("projects.list.batches", data.batch_count)}</span>
      <span className="inline-flex items-center gap-1.5"><Icons.video aria-hidden="true" className="size-3.5" />{t.plural("projects.list.videos", data.video_count)}</span>
      {data.video_count > 0 && <span className="ml-auto tabular-nums">{t("projects.list.exported", { done: data.completed_count, total: data.video_count })}</span>}
    </span>
    {data.video_count > 0 && <progress className="h-1 w-full overflow-hidden rounded-full bg-surface-3 [&::-webkit-progress-bar]:bg-surface-3 [&::-webkit-progress-value]:bg-ok" aria-hidden="true" max={data.video_count} value={data.completed_count} />}
    {badges && <span className="flex flex-wrap items-center gap-1.5">
      {data.running_count > 0 && <StatusBadge tone="info">
        <span aria-hidden="true" className="size-3 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" />
        {t("projects.list.running", { count: data.running_count })}
      </StatusBadge>}
      {data.attention_count > 0 && <StatusBadge tone="warn" icon={Icons.review}>{t("projects.list.attention", { count: data.attention_count })}</StatusBadge>}
      {data.failed_count > 0 && <StatusBadge tone="danger" icon={Icons.error}>{t("projects.list.failed", { count: data.failed_count })}</StatusBadge>}
    </span>}
    <span className="inline-flex items-center gap-1.5"><Icons.duration aria-hidden="true" className="size-3.5" />{t("projects.list.lastActivity", { when: formatUtc(data.last_activity_at, locale) })}</span>
  </span>;
}
