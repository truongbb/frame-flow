import { useEffect, useId, useState, type FormEvent } from "react";
import { Link } from "react-router";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { paths } from "@/app/paths";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import {
  changeAIRun, getAIRun, listAIConnections, listAIRuns, startAIRun, type AIRun, type AIRunState,
} from "./ai-api";
import { AIRunChanges } from "./AIRunChanges";
import "./ai-run.css";

const POLL_MS = 1500;
const TERMINAL = new Set<AIRunState>(["completed", "failed", "cancelled"]);
const PAUSED = new Set<AIRunState>(["waiting_auth", "waiting_quota", "waiting_review"]);
const STATE_LABEL: Record<AIRunState, string> = {
  queued: "Queued", running: "Running", waiting_job: "Waiting for media job", waiting_auth: "Waiting for authentication",
  waiting_quota: "Waiting for quota", waiting_review: "Needs review", completed: "Completed", failed: "Failed", cancelled: "Cancelled",
};
const humanize = (value: string) => value.replaceAll("_", " ");
const settingsLink = "/settings?section=ai-connections";

function formatRunEntry(entry: Record<string, unknown>) {
  const fields = Object.entries(entry).filter(([, value]) => value !== null && value !== "");
  return fields.map(([key, value]) => <div className="ai-run-entry-field" key={key}>
    <dt>{humanize(key)}</dt>
    <dd>{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
  </div>);
}

function RunEntries({ title, entries, empty }: { title: string; entries: AIRun["issues"]; empty: string }) {
  return <div className="ai-run-entries">
    <h3>{title}</h3>
    {entries.length > 0 ? <ul>{entries.map((entry, i) => <li key={i}>
      <dl>{formatRunEntry(entry)}</dl>
    </li>)}</ul> : <p className="muted">{empty}</p>}
  </div>;
}

const REVIEW_LABELS: Record<string, string> = {
  audio_review: "Audio review",
  audio_review_required: "Audio review",
  audio_review_unavailable: "Audio review",
  owner_review: "Your review",
  preview_review_required: "Preview review",
  source_review_required: "Source review",
  translation_review_required: "Translation review",
  translation_incomplete: "Translation still incomplete",
  speech_plan_required: "Speech plan",
  voice_needs_repair: "Voice audio needs repair",
};

function reviewIssue(entry: Record<string, unknown>) {
  const type = String(entry.type ?? entry.code ?? "review");
  return {
    label: REVIEW_LABELS[type] ?? humanize(type),
    detail: String(entry.detail ?? entry.message ?? entry.reason ?? "Review this item before resuming."),
  };
}

function ReviewGuidance({ run, projectId, sourceId }: { run: AIRun; projectId: string; sourceId: string }) {
  if (run.state !== "waiting_review" || ["request_unknown", "tool_unknown"].includes(run.step)) return null;
  const issues = run.issues.map(reviewIssue);
  const reviewLink = `${paths.editor(projectId, sourceId)}?view=approve`;
  const genericReason = !run.error_detail || run.error_detail === "The workflow requested a review.";
  return <aside className="ai-review-guidance" role="note" aria-label="Review required">
    <strong>{issues.length > 0 ? "What needs your review" : "Review checkpoint"}</strong>
    {issues.length > 0 ? <ul>{issues.map((issue, i) => <li key={`${issue.label}-${i}`}><strong>{issue.label}:</strong> {issue.detail}</li>)}</ul> :
      <p>{genericReason ? "The workflow paused without specifying a review item. " : "The pause reason is shown above. "}Saved results are kept.</p>}
    <p className="field-help">Subtitle approvals and this AI review checkpoint are tracked separately; approving subtitles does not approve audio or preview quality.</p>
    <p>These findings were saved when the run paused. If you have already addressed them, save your changes and choose Resume run to let AI recheck and continue.</p>
    <div className="section-actions">
      <Link className="button secondary small" to={paths.setup(projectId, sourceId)}>Open Setup</Link>
      {run.mode !== "manual_tab" && <Link className="button secondary small" to={reviewLink}>Duyệt</Link>}
    </div>
  </aside>;
}

export function AIRunPanel({
  api, projectId, sourceId, editorRevision, draftBlocked, onSourceChange, draftBlockReason, onSaveDraft, onReviewDraft,
}: {
  api: ApiLike;
  projectId: string;
  sourceId: string;
  editorRevision: number;
  draftBlocked: boolean;
  draftBlockReason?: string;
  onSaveDraft?(): void;
  onReviewDraft?(): void;
  onSourceChange(): void;
}) {
  const heading = useId();
  const connections = useResource(() => listAIConnections(api), [api]);
  const runs = useResource(() => listAIRuns(api, projectId, sourceId), [api, projectId, sourceId]);
  const [connectionId, setConnectionId] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [goal, setGoal] = useState("");
  const [maxTurns, setMaxTurns] = useState(20);
  const [maxRepairs, setMaxRepairs] = useState(5);
  const [resumeLimits, setResumeLimits] = useState<Record<string, number>>({});
  const [resumeTimeouts, setResumeTimeouts] = useState<Record<string, number>>({});
  const [resumeRepairs, setResumeRepairs] = useState<Record<string, number>>({});
  const [retryModels, setRetryModels] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [pollError, setPollError] = useState<ApiError | null>(null);
  const active = runs.data?.runs.find((r) => !TERMINAL.has(r.state));
  const run = runs.data?.runs.find((r) => r.id === selectedId) ?? active ?? runs.data?.runs[0];
  const showPauseDetail = run?.error_detail && !(run.state === "waiting_review" && run.issues.length > 0
    && (run.error_detail === "The workflow requested a review."
      || run.issues.some((issue) => reviewIssue(issue).detail === run.error_detail)));
  const resumeLimit = run ? resumeLimits[run.id] ?? Math.min(200,
    run.turn_count >= run.max_turns ? run.max_turns + 20 : run.max_turns) : 20;
  const resumeLimitValid = !!run && Number.isInteger(resumeLimit) && resumeLimit <= 200
    && resumeLimit >= run.max_turns && resumeLimit > run.turn_count;
  const resumeTimeout = run ? resumeTimeouts[run.id] ?? run.request_timeout_s ?? 180 : 180;
  const resumeRepair = run ? resumeRepairs[run.id] ?? Math.min(10,
    run.repair_count >= run.max_repairs ? run.max_repairs + 2 : run.max_repairs) : 3;
  const resumeRepairValid = !!run && Number.isInteger(resumeRepair) && resumeRepair <= 10
    && resumeRepair >= run.max_repairs;
  const retryModel = !!run && !!retryModels[run.id];
  const canResume = resumeLimitValid && resumeRepairValid && Number.isInteger(resumeTimeout) && resumeTimeout >= 1
    && resumeTimeout <= 300 && run?.step !== "tool_unknown" && (run?.step !== "request_unknown" || retryModel);
  const id = active?.id;
  const setRuns = runs.setData;
  const selectedConnection = connections.data?.connections.find((c) => c.id === connectionId);
  const connection = selectedConnection ?? connections.data?.connections[0];
  const changeCount = active?.changes.length;
  const activeState = active?.state;
  const observedRunId = active?.id ?? runs.data?.runs[0]?.id;
  const observedState = activeState ?? runs.data?.runs[0]?.state;
  const observedChanges = changeCount ?? runs.data?.runs[0]?.changes.length;

  useEffect(() => {
    if (observedChanges || (observedState && (PAUSED.has(observedState) || TERMINAL.has(observedState)))) onSourceChange();
  }, [observedRunId, observedState, observedChanges, onSourceChange]);

  useEffect(() => {
    if (!id || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll(runId: string) {
      let keepPolling = true;
      let delay = POLL_MS;
      try {
        const snapshot = await getAIRun(api, projectId, runId, controller.signal);
        if (controller.signal.aborted) return;
        setRuns((previous) => ({ runs: (previous?.runs ?? []).map((r) => r.id === runId ? snapshot : r) }));
        setPollError(null);
        keepPolling = !TERMINAL.has(snapshot.state);
      } catch (e) {
        delay = 5000;
        if (!controller.signal.aborted) setPollError(toApiError(e));
      }
      if (keepPolling && !controller.signal.aborted) timer = setTimeout(() => void poll(runId), delay);
    }
    timer = setTimeout(() => void poll(id), POLL_MS);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [api, projectId, id, busy, setRuns]);

  async function mutate(action: () => Promise<AIRun>) {
    if (busy) return;
    setBusy(true);
    setActionError(null);
    try {
      const snapshot = await action();
      setRuns((previous) => {
        const current = previous?.runs ?? [];
        return { runs: current.some((r) => r.id === snapshot.id)
          ? current.map((r) => r.id === snapshot.id ? snapshot : r)
          : [snapshot, ...current] };
      });
      setSelectedId(snapshot.id);
      setPollError(null);
    } catch (e) {
      setActionError(toApiError(e));
      await runs.reload();
    } finally {
      setBusy(false);
      setConfirmCancel(false);
    }
  }

  function start(e: FormEvent) {
    e.preventDefault();
    if (!connection || draftBlocked || active || busy || !runs.data || runs.loading || runs.error) return;
    const request = {
      connection_id: connection.id, expected_editor_revision: editorRevision, max_turns: maxTurns, max_repairs: maxRepairs,
      ...(goal.trim() && { goal: goal.trim() }),
    };
    void mutate(() => startAIRun(api, projectId, sourceId, request));
  }

  return <section className="editor-inspector ai-run-panel" aria-labelledby={heading}>
    <h2 id={heading}>AI Workflow</h2>
    <ErrorBanner error={runs.error} onRetry={() => void runs.reload()} />
    <ErrorBanner error={connections.error} onRetry={() => void connections.reload()} />
    <ErrorBanner error={pollError} onDismiss={() => setPollError(null)} />
    <ErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
    {(runs.loading || connections.loading) && <p role="status">Loading AI workflow…</p>}
    {draftBlocked && <div className="ai-review-guidance" role="status">
      <p>{draftBlockReason ?? "Save your editor changes and resolve any source conflict to start or resume a run."}</p>
      <div className="section-actions">
        {onSaveDraft && <button type="button" className="button primary small" disabled={busy} onClick={onSaveDraft}>Save editor changes</button>}
        {onReviewDraft && <button type="button" className="button secondary small" disabled={busy} onClick={onReviewDraft}>Review editor changes</button>}
      </div>
    </div>}
    {!active && runs.data && connections.data && (connection ? <form onSubmit={start}>
      <label className="field"><span className="form-label">AI connection</span>
        <select className="form-input" value={connection.id} disabled={busy} onChange={(e) => setConnectionId(e.target.value)}>
          {connections.data.connections.map((c) => <option key={c.id} value={c.id}>{c.label} · {c.model}</option>)}
        </select>
      </label>
      {!connection.key_present && <p className="field-help">This connection has no saved API key. <Link to={settingsLink}>Manage AI connections</Link></p>}
      {connection.capabilities.tools === false && <p className="field-error" role="note">The connection probe could not use tool calls.</p>}
      <label className="field"><span className="form-label">Instructions (optional)</span>
        <textarea className="form-input" rows={3} maxLength={3000} value={goal} disabled={busy} onChange={(e) => setGoal(e.target.value)} />
      </label>
      <div className="field-grid">
        <label className="field"><span className="form-label">Maximum turns</span>
          <input className="form-input" type="number" min={1} max={200} step={1} required value={Number.isNaN(maxTurns) ? "" : maxTurns} disabled={busy} onChange={(e) => setMaxTurns(e.target.valueAsNumber)} />
        </label>
        <label className="field"><span className="form-label">Maximum repairs</span>
          <input className="form-input" type="number" min={0} max={10} step={1} required value={Number.isNaN(maxRepairs) ? "" : maxRepairs} disabled={busy} onChange={(e) => setMaxRepairs(e.target.valueAsNumber)} />
        </label>
      </div>
      <p className="field-help">The workflow can send subtitle text and media samples to the selected endpoint, make saved content changes, and generate voice and preview jobs. Provider charges may apply.</p>
      <button type="submit" className="button primary" disabled={busy || draftBlocked || runs.loading || !!runs.error || connections.loading || !!connections.error || connection.capabilities.tools === false}>
        {busy ? "Working…" : "Start AI workflow"}
      </button>
    </form> : <p><Link to={settingsLink}>Add a Gemini connection in Settings</Link> to start an AI workflow.</p>)}
    {run && <>
      {(runs.data?.runs.length ?? 0) > 1 && <label className="field">
        <span className="form-label">Run history</span>
        <select className="form-input" value={run.id} disabled={busy} onChange={(e) => setSelectedId(e.target.value)}>
          {runs.data?.runs.map((r) => <option key={r.id} value={r.id}>{STATE_LABEL[r.state]} · {new Date(r.created_at).toLocaleString()}</option>)}
        </select>
      </label>}
      <div className="ai-run-summary">
        <p role="status"><strong>{STATE_LABEL[run.state]}</strong>{run.step && <span> · {humanize(run.step)}</span>}</p>
        <p className="muted">Turns {run.turn_count} / {run.max_turns} · Repairs {run.repair_count} / {run.max_repairs}</p>
        {showPauseDetail && <p className="field-error">{run.error_detail}</p>}
        <ReviewGuidance run={run} projectId={projectId} sourceId={sourceId} />
        {run.state === "waiting_auth" && <p>Check the connection in <Link to={settingsLink}>AI Connections</Link>. If you replace the key or edit the connection, cancel this run and start a new one.</p>}
        {PAUSED.has(run.state) && <label className="field">
          <span className="form-label" id={`${heading}-resume-limit`}>Total turn limit</span>
          <input className="form-input" type="number" min={Math.max(run.max_turns, run.turn_count + 1)} max={200} step={1}
            aria-labelledby={`${heading}-resume-limit`} aria-describedby={`${heading}-resume-help`}
            value={Number.isNaN(resumeLimit) ? "" : resumeLimit} disabled={busy}
            onChange={(e) => setResumeLimits((limits) => ({ ...limits, [run.id]: e.target.valueAsNumber }))} />
          <span className="field-help" id={`${heading}-resume-help`}>Total allowed calls, including {run.turn_count} already used. Resume keeps saved results and continues this run. Maximum 200.</span>
        </label>}
        {PAUSED.has(run.state) && <label className="field">
          <span className="form-label" id={`${heading}-resume-repairs`}>Total repair limit</span>
          <input className="form-input" type="number" min={run.max_repairs} max={10} step={1}
            aria-labelledby={`${heading}-resume-repairs`}
            value={Number.isNaN(resumeRepair) ? "" : resumeRepair} disabled={busy}
            onChange={(e) => setResumeRepairs((limits) => ({ ...limits, [run.id]: e.target.valueAsNumber }))} />
          <span className="field-help">Repair rounds, including {run.repair_count} already used. Maximum 10.</span>
        </label>}
        {PAUSED.has(run.state) && <label className="field">
          <span className="form-label">Request timeout (seconds)</span>
          <input className="form-input" type="number" min={1} max={300} step={1}
            value={Number.isNaN(resumeTimeout) ? "" : resumeTimeout} disabled={busy}
            onChange={(e) => setResumeTimeouts((timeouts) => ({ ...timeouts, [run.id]: e.target.valueAsNumber }))} />
        </label>}
        {run.step === "request_unknown" && <label className="field">
          <span><input type="checkbox" checked={retryModel} disabled={busy}
            onChange={(e) => setRetryModels((retries) => ({ ...retries, [run.id]: e.target.checked }))} />
            Retry unanswered model request</span>
          <span className="field-help">The provider may charge again. No tools from the missing response were executed. Saved results stay in this run.</span>
        </label>}
        {run.step === "tool_unknown" && <p className="field-error">A tool outcome is unknown. Resume is blocked to prevent duplicate changes.</p>}
        <div className="section-actions">
          {PAUSED.has(run.state) && <button type="button" className="button primary small" disabled={busy || draftBlocked || !canResume} onClick={() =>
            void mutate(() => changeAIRun(api, projectId, run.id, "resume", {
              max_turns: resumeLimit, max_repairs: resumeRepair, request_timeout_s: resumeTimeout,
              expected_editor_revision: editorRevision,
              ...(run.step === "request_unknown" && { retry_model_request: retryModel }),
            }))
          }>Resume run</button>}
          {!TERMINAL.has(run.state) && <button type="button" className="button secondary small" disabled={busy} onClick={() => setConfirmCancel(true)}>Cancel run</button>}
          {busy && <span role="status">Working…</span>}
        </div>
      </div>
      {(run.state !== "waiting_review" || ["request_unknown", "tool_unknown"].includes(run.step)) && <RunEntries title="Issues" entries={run.issues} empty="No issues reported." />}
      <AIRunChanges key={run.id} api={api} projectId={projectId} runId={run.id}
        changeCount={run.changes.length} runState={run.state} editorRevision={editorRevision}
        canRevert={!busy && !draftBlocked && (!active || PAUSED.has(active.state)) && (PAUSED.has(run.state) || TERMINAL.has(run.state))}
        onBusy={setBusy} onSourceChange={onSourceChange} />
      <RunEntries title="Run activity" entries={run.changes} empty="No changes recorded." />
      {Object.keys(run.usage).length > 0 && <details>
        <summary>Provider usage</summary>
        <dl>{formatRunEntry(run.usage)}</dl>
      </details>}
      {confirmCancel && <ConfirmDialog title="Cancel AI run" confirmLabel="Cancel run" pending={busy}
        message="Stop this workflow? Changes already saved by the workflow will remain in the editor."
        onCancel={() => setConfirmCancel(false)} onConfirm={() => void mutate(() => changeAIRun(api, projectId, run.id, "cancel"))}
      />}
    </>}
  </section>;
}
