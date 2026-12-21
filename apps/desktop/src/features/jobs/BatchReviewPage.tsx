import { useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { RenderReadyResponse } from "@/lib/api/types";
import { toApiError } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useCurrentProject } from "@/features/projects/project-store";
import { fromEnvelope, type BatchRouteState } from "@/features/sources/batch-route-state";
import { intakeOutcomeLabel } from "@/features/sources/intake-rows";
import { startReady } from "@/features/sources/api";
import { renderReady, startBatch } from "./api";
import { attentionLabel } from "./states";
import { useBatch, useSync, useSyncStatus } from "./sync-context";
import { BatchSources } from "@/features/sources/BatchSources";
import { Icon, type IconName } from "@/lib/ui/Icon";
import { batchStatusLabel, batchStatusTone, type Tone } from "./status-tones";
import { PipelineStartDialog, type PipelineUntil } from "@/features/sources/PipelineStartDialog";
import { DeleteWorkspaceButton } from "@/features/projects/DeleteWorkspaceButton";
import { paths } from "@/app/paths";

function StatTile({ icon, tone, value, label }: { icon: IconName; tone: Tone; value: number; label: string }) {
  return <div className="stat-tile"><span className={`stat-icon tone-${tone}`} aria-hidden="true"><Icon name={icon} size={18} /></span>
    <span className="stat-copy"><strong>{value}</strong><span>{label}</span></span></div>;
}

type Result = RenderReadyResponse["results"][number];

function resultText(r: Result): string {
  if (r.error_code === "DEPENDENCIES_STALE") return `Not rendered: dependencies changed — open in editor (${r.affected_ids.length} ${r.affected_ids.length === 1 ? "item" : "items"})`;
  if (r.error_code) return `Not rendered: ${attentionLabel(r.error_code)}`;
  return r.job_id ? "Rendering" : "Not rendered";
}

export function BatchReviewPage() {
  const { batchId = "" } = useParams();
  return <BatchReviewContent key={batchId} />;
}

function BatchReviewContent() {
  const navigate = useNavigate();
  const { batchId = "" } = useParams();
  const project = useCurrentProject();
  const api = useApi();
  const engine = useSync();
  const status = useSyncStatus();
  const routeState = (useLocation().state ?? {}) as BatchRouteState;
  const entry = useBatch(batchId);
  const [results, setResults] = useState<Record<string, Result>>({});
  const [busy, setBusy] = useState(false);
  const [startDialog, setStartDialog] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [startError, setStartError] = useState<ApiError | null>(() => (routeState.startError ? fromEnvelope(routeState.startError) : null));
  const view = entry?.view;
  const readyCount = useMemo(() => view?.sources.filter((s) => s.review.state === "ready").length ?? 0, [view]);
  const startableCount = useMemo(() => view?.sources.filter((s) => s.setup_status === "ready_to_start").length ?? 0, [view]);
  const [startNotice, setStartNotice] = useState<string | null>(null);

  async function startAllReady(until: PipelineUntil) {
    if (inFlight.current || startableCount === 0) return;
    inFlight.current = true; setBusy(true); setError(null); setStartNotice(null);
    try {
      const response = await startReady(api, project.id, batchId, { until });
      setStartDialog(false);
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
    {startDialog && <PipelineStartDialog pending={busy} onClose={() => setStartDialog(false)} onStart={(until) => void startAllReady(until)} />}
    <div className="page-heading">
      <div><h1>{b?.name || "Batch"}</h1>
        {b && <p className="batch-summary"><span className={`tone-pill tone-${batchStatusTone(b.status)}`}>{batchStatusLabel(b.status)}</span>{b.applied_preset?.name ? <span>Preset: {b.applied_preset.name}</span> : null}</p>}</div>
      <div className="heading-actions">
        {b && <DeleteWorkspaceButton kind="batch" id={batchId} projectId={project.id} name={b.name || "Batch"} onDeleted={() => navigate(paths.project(project.id))} />}
        <button type="button" className="button secondary" disabled={startableCount === 0 || busy} onClick={() => setStartDialog(true)}>Start all ready ({startableCount})</button>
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
    {view && <>
      <section className="stat-grid" aria-label="Batch summary">
        <StatTile icon="film" tone="accent" value={view.sources.length} label="Videos" />
        <StatTile icon="clock" tone="info" value={view.sources.filter((s) => s.setup_status === "processing" || s.setup_status === "downloading").length} label="Processing" />
        <StatTile icon="play" tone="ok" value={readyCount} label="Ready to render" />
        <StatTile icon="alert" tone="danger" value={view.sources.filter((s) => s.setup_status === "failed").length} label="Need retry" />
      </section>
      {b && <section className="batch-progress" aria-label="Batch progress">
        <div className="batch-progress-head"><span>Pipeline outcomes</span><span><strong>{b.completed_count}</strong> completed · <strong>{b.failed_count}</strong> failed · {b.input_count} total</span></div>
        <div className="progress-track" role="progressbar" aria-label="Batch completion" aria-valuemin={0} aria-valuemax={Math.max(b.input_count, 1)} aria-valuenow={b.completed_count + b.failed_count}>
          <span className="done" style={{ width: `${(b.completed_count / Math.max(b.input_count, 1)) * 100}%` }} />
          <span className="failed" style={{ width: `${(b.failed_count / Math.max(b.input_count, 1)) * 100}%` }} />
        </div>
      </section>}
      {Object.entries(results).map(([id, r]) => <p key={id} role="status" className={r.error_code ? "field-error" : "ok-text"}>{view.sources.find((s) => s.source.id === id)?.source.title ?? "Video"}: {resultText(r)}</p>)}
      <BatchSources key={`${project.id}:${batchId}`} projectId={project.id} batchId={batchId} />
    </>}
  </>;
}
