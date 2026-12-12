import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useNative } from "@/app/providers";
import { paths } from "@/app/paths";
import type { SourceSummaryModel } from "@/lib/api/types";
import { formatDurationMs } from "@/lib/format";
import { Icon } from "@/lib/ui/Icon";
import { JobActions } from "@/features/jobs/JobActions";
import { attentionLabel, jobKindLabel } from "@/features/jobs/states";
import { useJob } from "@/features/jobs/sync-context";
import { useSyncStore } from "@/features/jobs/sync-store";
import { outputLabel, PLATFORM_LABEL, REVIEW_LABEL } from "./labels";

/** Resolves an artifact to a media URL; null while loading, when absent, or when access fails. */
export function useMediaUrl(projectId: string, artifactId: string | null): string | null {
  const native = useNative();
  const [resolved, setResolved] = useState<{ id: string; url: string | null } | null>(null);
  useEffect(() => {
    if (!artifactId) return;
    let live = true;
    native.requestMediaUrl(projectId, artifactId).then((url) => { if (live) setResolved({ id: artifactId, url }); }, () => { if (live) setResolved({ id: artifactId, url: null }); });
    return () => { live = false; };
  }, [native, projectId, artifactId]);
  return artifactId && resolved?.id === artifactId ? resolved.url : null;
}

export function SourceCard({ projectId, summary }: { projectId: string; summary: SourceSummaryModel }) {
  const { source, review, latest_render: render, current_job: currentJob } = summary;
  const native = useNative();
  const thumb = useMediaUrl(projectId, summary.thumbnail_artifact_id);
  const [thumbFailed, setThumbFailed] = useState(false);
  const live = useJob(currentJob?.id ?? null, currentJob);
  const renderEntry = useSyncStore((s) => (render ? s.jobs[render.job_id] ?? null : null));
  const renderState = render ? (renderEntry && renderEntry.revision > render.revision ? renderEntry.state : render.state) : null;
  const frontier = useSyncStore((s) => (review.job_id ? s.jobs[review.job_id] ?? null : null));
  const frontierState = frontier?.state ?? review.job_state;
  const outcomeUnknown = review.reasons.includes("PROVIDER_OUTCOME_UNKNOWN");
  const errorCode = currentJob?.error_code ?? (outcomeUnknown ? "PROVIDER_OUTCOME_UNKNOWN" : null);
  return <article className="source-card" aria-label={source.title ?? source.source_ref}>
    <div className="source-thumb">
      {thumb && !thumbFailed ? <img src={thumb} alt="" onError={() => setThumbFailed(true)} /> : <div className="thumb-placeholder" data-testid="thumb-placeholder"><Icon name="film" size={26} /></div>}
      <span className="duration">{formatDurationMs(source.duration_ms ?? null)}</span>
    </div>
    <div className="source-body">
      <div className="source-meta"><span className={`platform-badge platform-${source.platform}`}>{PLATFORM_LABEL[source.platform]}</span>
        <span className={`review-pill review-${review.state}`}>{REVIEW_LABEL[review.state] ?? review.state}</span></div>
      <p className="source-ref" title={source.source_ref}>{source.title ? <strong>{source.title}</strong> : null}<span>{source.source_ref}</span></p>
      <dl className="source-status">
        <div><dt className="visually-hidden">Extraction</dt><dd>Extraction: {summary.active_extraction_status ?? "Not started"}</dd></div>
        <div><dt className="visually-hidden">Output</dt><dd>Output: {outputLabel(renderState)}</dd></div>
      </dl>
      {review.reasons.length > 0 && <ul className="reason-list">{review.reasons.map((r) => <li key={r}>{attentionLabel(r)}</li>)}</ul>}
      {live && currentJob && <div className="job-progress"><span>{jobKindLabel(currentJob.kind)} · {live.step}</span>
        {live.progress !== null && <progress value={live.progress} max={1} aria-label={`${jobKindLabel(currentJob.kind)} progress`} />}</div>}
      <div className="source-links">
        <Link className="text-link" to={paths.extraction(projectId, source.id)}>Set up extraction</Link>
        <Link className="text-link" to={paths.editor(projectId, source.id)}>Open in editor</Link>
        {render && renderState === "completed" && <button type="button" className="text-link" onClick={() => void native.revealInFolder(projectId, `outputs/${source.id}`).catch(() => undefined)}>Open output folder</button>}
      </div>
      {review.job_id && frontierState && <JobActions projectId={projectId} jobId={review.job_id} state={frontierState} errorCode={errorCode} />}
    </div>
  </article>;
}
