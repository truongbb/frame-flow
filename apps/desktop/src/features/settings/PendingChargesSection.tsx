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

/** Provider requests that may have been billed. Retrying one runs the acknowledgement flow of JobActions. */
export function PendingChargesSection() {
  const api = useApi();
  const generation = useGeneration();
  const project = useProjectStore((s) => (s.status === "ready" ? s.current : null));
  const projectId = project?.id ?? null;
  const res = useResource(() => (projectId ? scanOutcomeUnknown(api, projectId) : Promise.resolve(null)), [api, projectId, generation]);
  return <section className="settings-section" id="settings-pending" aria-labelledby="settings-pending-title">
    <h2 id="settings-pending-title">Requests with unknown outcome</h2>
    <p className="muted">A translation or voice request was sent but no answer came back, so the provider may have charged for it. Retrying sends it again and may be charged again.</p>
    {!project && <p className="empty-note">Open a project to review its pending provider requests.</p>}
    {project && <>
      <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
      {res.data && res.data.rows.length === 0 && <p className="empty-note">No requests with an unknown outcome in {project.name}.</p>}
      {res.data && res.data.rows.length > 0 && <div className="pending-list">
        {res.data.rows.map((s) => <div key={s.source.id} role="group" aria-label={s.source.source_ref} className="pending-row">
          <div className="pending-main"><span className="pending-ref">{s.source.source_ref}</span>
            <span className="muted small">{jobKindLabel(s.review.job_kind)} · Provider request outcome unknown</span></div>
          <JobActions projectId={project.id} jobId={s.review.job_id!} state={s.review.job_state ?? "waiting_review"} errorCode={REASON} onChanged={() => void res.reload()} />
        </div>)}
      </div>}
      {res.data?.truncated && <p className="muted small">Only the first {SCAN_LIMIT} videos of this project were checked.</p>}
      {res.data && <div className="section-actions"><button type="button" className="button secondary small" disabled={res.loading} onClick={() => void res.reload()}>Check again</button></div>}
    </>}
  </section>;
}
