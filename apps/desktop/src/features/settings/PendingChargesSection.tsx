import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { SourceSummaryModel } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { JobActions } from "@/features/jobs/JobActions";
import { jobKindLabel } from "@/features/jobs/states";
import { useProjectStore } from "@/features/projects/project-store";
import { listSources } from "@/features/sources/api";
import type { ApiLike } from "@/lib/api/api-like";

const SCAN_LIMIT = 500;
const PAGE = 200;
const REASON = "PROVIDER_OUTCOME_UNKNOWN";

/** Sources of the project whose review frontier is a provider request with an unknown outcome (first 500 sources). */
async function scanOutcomeUnknown(api: ApiLike, projectId: string): Promise<{ rows: SourceSummaryModel[]; truncated: boolean }> {
  const rows: SourceSummaryModel[] = [];
  let cursor: string | null = null;
  let seen = 0;
  do {
    const page = await listSources(api, projectId, { cursor, limit: Math.min(PAGE, SCAN_LIMIT - seen) });
    const remaining = SCAN_LIMIT - seen;
    seen += Math.min(page.items.length, remaining);
    rows.push(...page.items.slice(0, remaining).filter((s) => s.review.reasons.includes(REASON) && s.review.job_id));
    cursor = page.next_cursor;
  } while (cursor && seen < SCAN_LIMIT);
  return { rows, truncated: cursor !== null };
}

/** Provider requests that may have been billed. Retrying one runs the acknowledgement flow of JobActions.
 *  `onlyIfAny` keeps the section away until the open project has such a request (or it cannot be ruled out). */
export function PendingChargesSection({ onlyIfAny = false }: { onlyIfAny?: boolean }) {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const project = useProjectStore((s) => (s.status === "ready" ? s.current : null));
  const projectId = project?.id ?? null;
  const res = useResource(() => (projectId ? scanOutcomeUnknown(api, projectId) : Promise.resolve(null)), [api, projectId, generation]);
  const mayHaveAny = res.error !== null || (res.data?.rows.length ?? 0) > 0 || res.data?.truncated === true;
  if (onlyIfAny && !(project && mayHaveAny)) return null;
  return <Section icon={Icons.pendingCharge} title={t("settings.pending.title")}>
    <p className="text-base text-muted">{t("settings.pending.description")}</p>
    {!project && <p className="text-base text-muted">{t("settings.pending.noProject")}</p>}
    {project && <>
      <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
      {res.data && res.data.rows.length === 0 && <p className="text-base text-muted">{t("settings.pending.empty", { project: project.name })}</p>}
      {res.data && res.data.rows.length > 0 && <div className="flex flex-col gap-2">
        {res.data.rows.map((s) => <div key={s.source.id} role="group" aria-label={s.source.source_ref} className="flex flex-col gap-2 rounded-lg border border-border p-3">
          <div className="flex min-w-0 flex-col gap-0.5">
            <span className="truncate font-mono text-base text-text-strong">{s.source.source_ref}</span>
            <span className="text-sm text-muted">{t("settings.pending.kindLine", { kind: jobKindLabel(s.review.job_kind) })}</span>
          </div>
          <JobActions projectId={project.id} jobId={s.review.job_id!} state={s.review.job_state ?? "waiting_review"} errorCode={REASON} onChanged={() => void res.reload()} />
        </div>)}
      </div>}
      {res.data?.truncated && <p className="text-sm text-muted">{t("settings.pending.truncated", { limit: SCAN_LIMIT })}</p>}
      {res.data && <div className="flex items-center gap-2">
        <Button type="button" variant="outline" size="sm" disabled={res.loading} onClick={() => void res.reload()}><Icons.refresh aria-hidden="true" />{t("common.screens.checkAgain")}</Button>
      </div>}
    </>}
  </Section>;
}
