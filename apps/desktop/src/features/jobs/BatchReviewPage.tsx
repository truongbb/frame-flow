import { useMemo, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router";
import { paths } from "@/app/paths";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { BatchSourceItem, RenderReadyResponse } from "@/lib/api/types";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useCurrentProject } from "@/features/projects/project-store";
import { fromEnvelope, type BatchRouteState } from "@/features/sources/batch-route-state";
import { intakeOutcomeLabel } from "@/features/sources/intake-rows";
import { PLATFORM_LABEL } from "@/features/sources/labels";
import { startReady } from "@/features/sources/api";
import { SETUP_STATUS_LABEL } from "@/features/sources/video-setup-model";
import { renderReady, startBatch } from "./api";
import { JobActions } from "./JobActions";
import { attentionLabel, jobKindLabel, jobStateLabel } from "./states";
import { useBatch, useSync, useSyncStatus } from "./sync-context";
import { useSyncStore } from "./sync-store";

const GROUPS: { title: string; states: string[] }[] = [
  { title: "Needs attention", states: ["needs_attention"] },
  { title: "Ready", states: ["ready"] },
  { title: "Failed", states: ["failed"] },
  { title: "In progress", states: ["pending", "processing"] },
];
const BATCH_STATUS: Record<string, string> = { created: "Created", running: "Running", needs_review: "Needs review", completed: "Completed", failed: "Failed", cancelled: "Cancelled" };
type Result = RenderReadyResponse["results"][number];

function resultText(r: Result): string {
  if (r.error_code === "DEPENDENCIES_STALE") return `Not rendered: dependencies changed — open in editor (${r.affected_ids.length} ${r.affected_ids.length === 1 ? "item" : "items"})`;
  if (r.error_code) return `Not rendered: ${attentionLabel(r.error_code)}`;
  return r.job_id ? "Rendering" : "Not rendered";
}

function ItemRow({ projectId, item, result }: { projectId: string; item: BatchSourceItem; result?: Result }) {
  const { source, review } = item;
  const entry = useSyncStore((s) => (review.job_id ? s.jobs[review.job_id] ?? null : null));
  const state = entry?.state ?? review.job_state;
  const kind = entry?.job?.kind ?? review.job_kind;
  const failed = review.state === "failed";
  return <li className="review-row" aria-label={source.title ?? source.source_ref}>
    <div className="review-main">
      <div className="source-meta"><span className={`platform-badge platform-${source.platform}`}>{PLATFORM_LABEL[source.platform]}</span>
        <span className={`setup-pill setup-${item.setup_status}`}>{SETUP_STATUS_LABEL[item.setup_status]}</span>
        {kind && <span className="job-chip">{jobKindLabel(kind)} · {jobStateLabel(state)}{entry?.step ? ` · ${entry.step}` : ""}</span>}</div>
      <p className="source-ref" title={source.source_ref}>{source.title && <strong>{source.title}</strong>}<span>{source.source_ref}</span></p>
      {entry?.progress !== null && entry?.progress !== undefined && state === "running" && <progress value={entry.progress} max={1} aria-label={`${jobKindLabel(kind)} progress`} />}
      {review.reasons.length > 0 && <ul className="reason-list">{review.reasons.map((r) => <li key={r}>{attentionLabel(r)}{failed && attentionLabel(r) !== r && <> <code className="reason-code">{r}</code></>}</li>)}</ul>}
      {result && <p className="render-result" role="status">{resultText(result)}</p>}
    </div>
    <div className="review-actions">
      <Link className="text-link" to={paths.setup(projectId, source.id)}>Set up</Link>
      <Link className="text-link" to={paths.editor(projectId, source.id)}>Open in editor</Link>
      {review.job_id && state && <JobActions projectId={projectId} jobId={review.job_id} state={state}
        errorCode={review.reasons.includes("PROVIDER_OUTCOME_UNKNOWN") ? "PROVIDER_OUTCOME_UNKNOWN" : entry?.job?.error_code ?? null} />}
    </div>
  </li>;
}

export function BatchReviewPage() {
  const { batchId = "" } = useParams();
  const project = useCurrentProject();
  const api = useApi();
  const engine = useSync();
  const status = useSyncStatus();
  const routeState = (useLocation().state ?? {}) as BatchRouteState;
  const entry = useBatch(batchId);
  const [results, setResults] = useState<Record<string, Result>>({});
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [startError, setStartError] = useState<ApiError | null>(() => (routeState.startError ? fromEnvelope(routeState.startError) : null));
  const view = entry?.view;
  const readyCount = useMemo(() => view?.sources.filter((s) => s.review.state === "ready").length ?? 0, [view]);
  const startableCount = useMemo(() => view?.sources.filter((s) => s.setup_status === "ready_to_start").length ?? 0, [view]);
  const [startNotice, setStartNotice] = useState<string | null>(null);

  async function startAllReady() {
    if (inFlight.current || startableCount === 0) return;
    inFlight.current = true; setBusy(true); setError(null); setStartNotice(null);
    try {
      const response = await startReady(api, project.id, batchId);
      const started = response.results.filter((r) => r.started).length;
      const failed = response.results.filter((r) => r.error_code).length;
      setStartNotice(`Started ${started} video${started === 1 ? "" : "s"}${failed ? `; ${failed} could not start (open Set up)` : ""}.`);
      await engine.refetchBatch(batchId).catch(() => undefined);
    } catch (e) { setError(toApiError(e)); }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function renderAll() {
    if (inFlight.current || readyCount === 0) return;
    inFlight.current = true; setBusy(true); setError(null);
    try {
      const response = await renderReady(api, project.id, batchId);
      setResults(Object.fromEntries(response.results.map((r) => [r.source_id, r])));
      await engine.refetchBatch(batchId).catch(() => undefined);
    } catch (e) { setError(toApiError(e)); }
    finally { inFlight.current = false; setBusy(false); }
  }
  async function retryStart() {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true);
    try { await startBatch(api, project.id, batchId, { downloadOnly: true }); setStartError(null); }
    catch (e) {
      const err = toApiError(e);
      if (err.code === "INVALID_STATE_TRANSITION") setStartError(null); else setStartError(err);
    } finally {
      await engine.refetchBatch(batchId).catch(() => undefined);
      inFlight.current = false; setBusy(false);
    }
  }

  const importIssues = (routeState.intakeItems ?? []).filter((i) => i.outcome !== "created");
  const skipped = routeState.startResult?.skipped ?? [];
  const b = view?.batch;
  return <>
    <Link className="text-link back-button" to={paths.project(project.id)}>← {project.name}</Link>
    <div className="page-heading">
      <div><div className="eyebrow">BATCH REVIEW</div><h1>Batch</h1>
        {b && <p className="batch-summary"><span className="status-pill">{BATCH_STATUS[b.status] ?? b.status}</span> {b.completed_count + b.failed_count} of {b.input_count} done{b.applied_preset?.name ? ` · Preset: ${b.applied_preset.name}` : ""}</p>}</div>
      <div className="heading-actions">
        <button type="button" className="button secondary" disabled={startableCount === 0 || busy} onClick={() => void startAllReady()}>Start all ready ({startableCount})</button>
        <button type="button" className="button primary" disabled={readyCount === 0 || busy} onClick={() => void renderAll()}>Render all ready ({readyCount})</button>
      </div>
    </div>
    {startNotice && <p className="render-result" role="status">{startNotice}</p>}
    <ErrorBanner error={startError} >{startError && <button type="button" className="button secondary small" disabled={busy} onClick={() => void retryStart()}>Retry start</button>}</ErrorBanner>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {status === "error" && engine.error && <ErrorBanner error={"status" in engine.error ? engine.error : toApiError(new Error(engine.error.message))} />}
    {(importIssues.length > 0 || skipped.length > 0) && <section className="panel" aria-labelledby="import-title"><h2 id="import-title" className="section-heading">Import results</h2>
      <ul className="plain-list">
        {importIssues.map((i) => <li key={`i${i.index}`}>Row {i.index + 1}: {intakeOutcomeLabel(i)}</li>)}
        {skipped.map((s) => <li key={`s${s.source_id}`}>Not started ({s.source_id}): {s.reason === "failed_import" ? "import failed" : s.reason === "already_running" ? "already running" : s.reason}</li>)}
      </ul></section>}
    {!view && <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Loading batch…</h3></div>}
    {view && GROUPS.map((g) => {
      const items = view.sources.filter((s) => g.states.includes(s.review.state));
      if (items.length === 0) return null;
      return <section key={g.title} className="review-group" aria-labelledby={`group-${g.title.replace(/\s+/g, "-")}`}>
        <h2 id={`group-${g.title.replace(/\s+/g, "-")}`} className="section-heading">{g.title} <span className="count">{items.length}</span></h2>
        <ul className="review-list">{items.map((item) => <ItemRow key={item.source.id} projectId={project.id} item={item} result={results[item.source.id]} />)}</ul>
      </section>;
    })}
  </>;
}
