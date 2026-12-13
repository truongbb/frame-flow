import { useState } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { formatUtc } from "@/lib/format";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { jobStateLabel } from "@/features/jobs/states";
import { getTools, rollbackYtDlp, updateYtDlp } from "./api";
import { useJobEnds, useJobEntries } from "./job-progress";

const ROLLBACK_COPY: Record<string, string> = {
  TOOL_UPDATE_IN_PROGRESS: "An update is running",
  TOOL_ROLLBACK_UNAVAILABLE: "No previous version",
  TOOL_SMOKE_TEST_FAILED: "Previous version failed its check; current version kept",
};

/** yt-dlp version, update (a job tracked by events) and rollback. */
export function ToolsSection() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => getTools(api), [api, generation]);
  const [startedJob, setStartedJob] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [ended, setEnded] = useState<ReadonlySet<string>>(new Set());

  const ytdlp = res.data?.ytdlp ?? null;
  const candidate = startedJob ?? ytdlp?.update_job?.id ?? null;
  const jobId = candidate && !ended.has(candidate) ? candidate : null;
  const ids = jobId ? [jobId] : [];
  const entry = useJobEntries(ids)[jobId ?? ""];
  useJobEnds(ids, (id, state) => {
    setEnded((s) => new Set(s).add(id));
    setStartedJob((cur) => (cur === id ? null : cur));
    setFailed(state === "failed");
    void res.reload();
  }, () => void reconcile());

  async function reconcile() {
    const observed = startedJob;
    const data = await res.reloadAndGet();
    // Only an accepted authoritative response may replace the local POST overlay.
    // A newer POST that completed during this request keeps its own job ID.
    if (data && observed) setStartedJob((current) => current === observed ? data.ytdlp.update_job?.id ?? null : current);
  }

  const running = jobId !== null;
  async function update() {
    setBusy(true); setError(null); setNote(null); setFailed(false);
    try { const { job_id } = await updateYtDlp(api); setStartedJob(job_id); }
    catch (e) { setError(toApiError(e)); }
    finally { setBusy(false); }
  }
  async function rollback() {
    setBusy(true); setError(null); setNote(null); setFailed(false);
    try { res.setData(await rollbackYtDlp(api)); }
    catch (e) {
      const err = toApiError(e);
      const copy = isApiError(err) ? ROLLBACK_COPY[err.code] : undefined;
      if (copy) setNote(copy); else setError(err);
    } finally { setBusy(false); }
  }
  const state = entry?.state ?? (ytdlp?.update_job?.id === jobId ? ytdlp?.update_job?.state : undefined);
  return <section className="settings-section" id="settings-tools" aria-labelledby="settings-tools-title">
    <h2 id="settings-tools-title">Download tool (yt-dlp)</h2>
    <p className="muted">yt-dlp downloads videos from Bilibili, Douyin and RedNote. Sites change often; update when downloads start failing.</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {ytdlp && <dl className="meta-grid">
      <div><dt>Active version</dt><dd>{ytdlp.active ? <span className="mono">{ytdlp.active.version}</span> : "Not installed"}</dd></div>
      {ytdlp.active && <div><dt>Installed</dt><dd>{formatUtc(ytdlp.active.installed_at)}</dd></div>}
      <div><dt>Previous version</dt><dd>{ytdlp.previous ? <span className="mono">{ytdlp.previous.version}</span> : "None"}</dd></div>
    </dl>}
    {running && <div className="job-progress" role="group" aria-label="yt-dlp update">
      <span>Updating · {jobStateLabel(state ?? "queued")}{entry?.step ? ` · ${entry.step}` : ""}</span>
      {entry && entry.progress !== null && <progress value={entry.progress} max={1} aria-label="yt-dlp update progress" />}
    </div>}
    {failed && !running && <p className="warn-text" role="status">Update failed — the previous version is still active</p>}
    {note && <p className="warn-text" role="status">{note}</p>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {ytdlp && <div className="section-actions">
      <button type="button" className="button primary" disabled={busy || running} onClick={() => void update()}>Update yt-dlp</button>
      {ytdlp.previous && <button type="button" className="button secondary" disabled={busy || running} onClick={() => void rollback()}>Roll back to {ytdlp.previous.version}</button>}
    </div>}
  </section>;
}
