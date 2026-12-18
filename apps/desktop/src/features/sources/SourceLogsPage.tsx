import { useEffect, useState } from "react";
import { useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { useCurrentProject } from "@/features/projects/project-store";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { jobKindLabel, jobStateLabel } from "@/features/jobs/states";
import { getSourceLogs } from "./api";
import "./extraction-logs.css";

function time(value: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString();
}

export function SourceLogsPage() {
  const { sourceId = "" } = useParams();
  const project = useCurrentProject();
  const api = useApi();
  const generation = useGeneration();
  const logs = useResource(() => getSourceLogs(api, project.id, sourceId), [api, generation, project.id, sourceId]);
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const reload = logs.reload;
  useEffect(() => {
    if (!autoRefresh || logs.loading) return;
    const timer = window.setInterval(() => { if (document.visibilityState !== "hidden") void reload(); }, 3000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, logs.loading, logs.data, logs.error, reload]);
  const entries = logs.data?.entries.filter((entry) => !errorsOnly || ["ERROR", "CRITICAL", "WARNING"].includes(entry.level)) ?? [];
  return <section className="source-logs-page" aria-label="Video logs">
    <div className="page-heading"><div><h1>Video logs</h1><p>Step history and diagnostics for this video.</p></div>
      <div className="heading-actions"><label className="check-row"><input type="checkbox" checked={autoRefresh} onChange={(event) => setAutoRefresh(event.target.checked)} />Auto-refresh</label>
        <button className="button secondary small" disabled={logs.loading} onClick={() => void reload()}>Refresh</button></div></div>
    <ErrorBanner error={logs.error} />
    {logs.loading && !logs.data && <p role="status">Loading logs…</p>}
    {logs.data && <>
      <section className="panel video-run-history"><h2>Step history</h2>
        {logs.data.jobs.length === 0 ? <p className="field-help">No steps have run yet.</p> : logs.data.jobs.map((job) => <details key={job.id} className="video-run" open={job.state === "failed" || job.state === "waiting_review"}>
          <summary><strong>{jobKindLabel(job.kind)}</strong><span>{jobStateLabel(job.state)}</span><time dateTime={job.updated_at}>{time(job.updated_at)}</time></summary>
          <div className="video-run-detail"><p>Started {time(job.started_at)} · Finished {time(job.finished_at)}</p>
            {job.error_code && <p className="field-error"><strong>{job.error_code}</strong>{job.error_detail ? ` · ${job.error_detail}` : ""}</p>}
            {job.attempt_history.map((attempt) => <p key={attempt.id}>Attempt {attempt.attempt_number} · {attempt.state} · {time(attempt.started_at)}{attempt.error_code ? ` · ${attempt.error_code}` : ""}</p>)}
          </div></details>)}
      </section>
      <section className="panel video-log-panel"><div className="section-heading"><h2>Run log</h2><label className="check-row"><input type="checkbox" checked={errorsOnly} onChange={(event) => setErrorsOnly(event.target.checked)} />Warnings and errors only</label></div>
        <p className="field-help">Newest first. Detailed logs are recorded for runs started with this app version; older runs keep their step history.</p>
        {logs.data.truncated && <p className="field-help">Showing recent history and log records.</p>}
        <div className="video-log-scroll" role="region" aria-label="Scrollable run log" tabIndex={0}>
        {entries.length === 0 ? <p className="field-help">{errorsOnly ? "No warnings or errors recorded." : "No detailed log entries yet."}</p> : <ol className="video-log-list" aria-label="Run log entries">{entries.map((entry) => <li key={entry.id} data-level={entry.level}>
          <div className="video-log-meta"><time dateTime={entry.timestamp}>{time(entry.timestamp)}</time><span>{entry.level}</span><span>{jobKindLabel(entry.kind)} · Attempt {entry.attempt}</span></div>
          <pre>{entry.message}</pre>
        </li>)}</ol>}
        </div>
      </section>
    </>}
  </section>;
}
