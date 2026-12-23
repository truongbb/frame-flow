import { useEffect, useId, useState, type FormEvent } from "react";
import { Link } from "react-router";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { hasMessage, useT, type T } from "@/i18n";
import { Section } from "@/components/app/Section";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  changeAIRun, getAIRun, listAIConnections, listAIRuns, startAIRun, type AIRun, type AIRunState,
} from "./ai-api";
import { AIRunChanges } from "./AIRunChanges";
import { ReviewGuidance } from "./ReviewGuidance";
import type { EditorState } from "@/lib/api/types";

const POLL_MS = 1500;
const TERMINAL = new Set<AIRunState>(["completed", "failed", "cancelled"]);
const PAUSED = new Set<AIRunState>(["waiting_auth", "waiting_quota", "waiting_review"]);
/** A run state's label; an unknown state is shown as received. */
function stateLabel(t: T, state: string): string {
  const key = `studio.ai.run.states.${state}`;
  return hasMessage(key) ? t(key) : state;
}
const humanize = (value: string) => value.replaceAll("_", " ");
const settingsLink = "/settings?section=ai-connections";
const LINK = "text-accent-strong underline-offset-4 hover:underline";
const SELECT = "h-8 w-full rounded-md border border-border-strong bg-transparent px-2 text-base text-text disabled:opacity-50";
const DETAILS_SUMMARY = "cursor-pointer text-sm font-medium text-text";

function formatRunEntry(entry: Record<string, unknown>) {
  const fields = Object.entries(entry).filter(([, value]) => value !== null && value !== "");
  return fields.map(([key, value]) => <div className="flex flex-col" key={key}>
    <dt className="text-xs text-muted">{humanize(key)}</dt>
    <dd className="m-0 break-words text-sm text-text-body">{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
  </div>);
}

function RunEntries({ title, entries, empty }: { title: string; entries: AIRun["issues"]; empty: string }) {
  return <div className="flex flex-col gap-1.5">
    <h3 className="m-0 text-sm font-semibold text-text-strong">{title}</h3>
    {entries.length > 0 ? <ul className="m-0 flex list-none flex-col gap-1.5 p-0">{entries.map((entry, i) => <li key={i}
      className="rounded-md border border-border p-2">
      <dl className="m-0 flex flex-col gap-1">{formatRunEntry(entry)}</dl>
    </li>)}</ul> : <p className="m-0 text-sm text-muted">{empty}</p>}
  </div>;
}

export function AIRunPanel({
  api, projectId, sourceId, editorRevision, draftBlocked, onSourceChange, draftBlockReason, onSaveDraft, onReviewDraft, editorState, onListenAudio,
}: {
  api: ApiLike;
  projectId: string;
  sourceId: string;
  editorRevision: number;
  draftBlocked: boolean;
  draftBlockReason?: string;
  onSaveDraft?(): void;
  onReviewDraft?(): void;
  onListenAudio?(): void;
  editorState?: EditorState;
  onSourceChange(): void;
}) {
  const t = useT();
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
  const resumeLimit = run ? resumeLimits[run.id] ?? Math.min(200,
    run.turn_count >= run.max_turns ? run.max_turns + 20 : run.max_turns) : 20;
  const resumeLimitValid = !!run && Number.isInteger(resumeLimit) && resumeLimit <= 200
    && resumeLimit >= run.max_turns && resumeLimit > run.turn_count;
  const resumeTimeout = run ? resumeTimeouts[run.id] ?? run.request_timeout_s ?? 180 : 180;
  const resumeRepair = run ? resumeRepairs[run.id] ?? Math.min(10,
    run.repair_count >= run.max_repairs ? run.max_repairs + 2 : run.max_repairs) : 5;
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

  return <Section icon={Icons.ai} title={t("studio.ai.run.title")}>
    <ErrorBanner error={runs.error} onRetry={() => void runs.reload()} />
    <ErrorBanner error={connections.error} onRetry={() => void connections.reload()} />
    <ErrorBanner error={pollError} onDismiss={() => setPollError(null)} />
    <ErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
    {(runs.loading || connections.loading) && <p role="status" className="m-0 text-sm text-muted">{t("studio.ai.run.loading")}</p>}
    {draftBlocked && <div className="flex flex-col gap-2 rounded-md border border-warn-border bg-warn-bg p-3 text-sm text-text-body" role="status">
      <p className="m-0">{draftBlockReason ?? t("studio.ai.run.blockedDefault")}</p>
      <div className="flex flex-wrap gap-2">
        {onSaveDraft && <Button type="button" size="sm" disabled={busy} onClick={onSaveDraft}>{t("studio.ai.run.saveDraft")}</Button>}
        {onReviewDraft && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={onReviewDraft}>{t("studio.ai.run.reviewDraft")}</Button>}
      </div>
    </div>}
    {!active && runs.data && connections.data && (connection ? <form className="flex flex-col gap-3" onSubmit={start}>
      <Field label={t("studio.ai.run.connection")} htmlFor={`${heading}-connection`}>
        <select id={`${heading}-connection`} className={SELECT} value={connection.id} disabled={busy} onChange={(e) => setConnectionId(e.target.value)}>
          {connections.data.connections.map((c) => <option key={c.id} value={c.id}>{c.label} · {c.model}</option>)}
        </select>
      </Field>
      {!connection.key_present && <p className="m-0 text-sm text-muted">
        {t("studio.ai.run.noKey")} <Link className={LINK} to={settingsLink}>{t("studio.ai.run.manageConnections")}</Link>
      </p>}
      {connection.capabilities.tools === false && <p className="m-0 text-sm text-danger" role="note">{t("studio.ai.run.noTools")}</p>}
      <Field label={t("studio.ai.run.instructions")} htmlFor={`${heading}-goal`}>
        <Textarea id={`${heading}-goal`} rows={3} maxLength={3000} value={goal} disabled={busy} onChange={(e) => setGoal(e.target.value)} />
      </Field>
      <FieldPair>
        <Field label={t("studio.ai.run.maxTurns")} htmlFor={`${heading}-turns`}>
          <Input id={`${heading}-turns`} type="number" min={1} max={200} step={1} required value={Number.isNaN(maxTurns) ? "" : maxTurns} disabled={busy} onChange={(e) => setMaxTurns(e.target.valueAsNumber)} />
        </Field>
        <Field label={t("studio.ai.run.maxRepairs")} htmlFor={`${heading}-repairs`}>
          <Input id={`${heading}-repairs`} type="number" min={0} max={10} step={1} required value={Number.isNaN(maxRepairs) ? "" : maxRepairs} disabled={busy} onChange={(e) => setMaxRepairs(e.target.valueAsNumber)} />
        </Field>
      </FieldPair>
      <p className="m-0 text-sm text-muted">{t("studio.ai.run.disclosure")}</p>
      <Button type="submit" className="self-start" disabled={busy || draftBlocked || runs.loading || !!runs.error || connections.loading || !!connections.error || connection.capabilities.tools === false}>
        {busy ? t("studio.ai.run.working") : t("studio.ai.run.start")}
      </Button>
    </form> : <p className="m-0 text-sm text-text-body">
      <Link className={LINK} to={settingsLink}>{t("studio.ai.run.addConnection")}</Link> {t("studio.ai.run.addConnectionTail")}
    </p>)}
    {run && <>
      {(runs.data?.runs.length ?? 0) > 1 && <Field label={t("studio.ai.run.history")} htmlFor={`${heading}-history`}>
        <select id={`${heading}-history`} className={SELECT} value={run.id} disabled={busy} onChange={(e) => setSelectedId(e.target.value)}>
          {runs.data?.runs.map((r) => <option key={r.id} value={r.id}>{stateLabel(t, r.state)} · {new Date(r.created_at).toLocaleString()}</option>)}
        </select>
      </Field>}
      <div className="flex flex-col gap-3">
        <p role="status" className="m-0 text-base"><strong className="font-semibold text-text-strong">{stateLabel(t, run.state)}</strong></p>
        <ReviewGuidance run={run} editorState={editorState} onReviewSubtitles={onReviewDraft} onListenAudio={onListenAudio} />
        {run.state === "waiting_auth" && <p className="m-0 text-sm text-text-body">
          {t("studio.ai.run.waitingAuth")} <Link className={LINK} to={settingsLink}>{t("studio.ai.run.manageConnections")}</Link>
        </p>}
        {PAUSED.has(run.state) && <details className="flex flex-col gap-3 rounded-md border border-border p-2.5"
          open={run.turn_count >= run.max_turns || run.repair_count >= run.max_repairs}>
          <summary className={DETAILS_SUMMARY}>{t("studio.ai.run.settings")}</summary>
          <div className="mt-3 flex flex-col gap-3">
            <Field label={t("studio.ai.run.turnLimit")} htmlFor={`${heading}-resume-limit`}
              help={t("studio.ai.run.turnHelp", { used: run.turn_count })}>
              <Input id={`${heading}-resume-limit`} type="number" min={Math.max(run.max_turns, run.turn_count + 1)} max={200} step={1}
                aria-describedby={`${heading}-resume-limit-help`}
                value={Number.isNaN(resumeLimit) ? "" : resumeLimit} disabled={busy}
                onChange={(e) => setResumeLimits((limits) => ({ ...limits, [run.id]: e.target.valueAsNumber }))} />
            </Field>
            <Field label={t("studio.ai.run.repairLimit")} htmlFor={`${heading}-resume-repairs`}
              help={t("studio.ai.run.repairHelp", { used: run.repair_count })}>
              <Input id={`${heading}-resume-repairs`} type="number" min={run.max_repairs} max={10} step={1}
                aria-describedby={`${heading}-resume-repairs-help`}
                value={Number.isNaN(resumeRepair) ? "" : resumeRepair} disabled={busy}
                onChange={(e) => setResumeRepairs((limits) => ({ ...limits, [run.id]: e.target.valueAsNumber }))} />
            </Field>
            <Field label={t("studio.ai.run.timeout")} htmlFor={`${heading}-resume-timeout`}>
              <Input id={`${heading}-resume-timeout`} type="number" min={1} max={300} step={1}
                value={Number.isNaN(resumeTimeout) ? "" : resumeTimeout} disabled={busy}
                onChange={(e) => setResumeTimeouts((timeouts) => ({ ...timeouts, [run.id]: e.target.valueAsNumber }))} />
            </Field>
          </div>
        </details>}
        {run.step === "request_unknown" && <div className="flex flex-col gap-1">
          <label className="flex items-center gap-2 text-sm font-medium text-text-strong">
            <input type="checkbox" className="accent-accent-solid" checked={retryModel} disabled={busy} aria-describedby={`${heading}-retry-help`}
              onChange={(e) => setRetryModels((retries) => ({ ...retries, [run.id]: e.target.checked }))} />
            {t("studio.ai.run.retryModel")}
          </label>
          <p id={`${heading}-retry-help`} className="m-0 text-sm text-muted">{t("studio.ai.run.retryModelHelp")}</p>
        </div>}
        {run.step === "tool_unknown" && <p className="m-0 text-sm text-danger">{t("studio.ai.run.toolUnknown")}</p>}
        <div className="flex flex-wrap items-center gap-2">
          {PAUSED.has(run.state) && <Button type="button" size="sm" disabled={busy || draftBlocked || !canResume} onClick={() =>
            void mutate(() => changeAIRun(api, projectId, run.id, "resume", {
              max_turns: resumeLimit, max_repairs: resumeRepair, request_timeout_s: resumeTimeout,
              expected_editor_revision: editorRevision,
              ...(run.step === "request_unknown" && { retry_model_request: retryModel }),
            }))
          }><Icons.start aria-hidden="true" />{t("studio.ai.run.resume")}</Button>}
          {!TERMINAL.has(run.state) && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setConfirmCancel(true)}>
            <Icons.cancel aria-hidden="true" />{t("studio.ai.run.cancel")}
          </Button>}
          {busy && <span role="status" className="text-sm text-muted">{t("studio.ai.run.working")}</span>}
        </div>
      </div>
      <AIRunChanges key={run.id} api={api} projectId={projectId} runId={run.id}
        changeCount={run.changes.length} runState={run.state} editorRevision={editorRevision}
        canRevert={!busy && !draftBlocked && (!active || PAUSED.has(active.state)) && (PAUSED.has(run.state) || TERMINAL.has(run.state))}
        onBusy={setBusy} onSourceChange={onSourceChange} />
      <details className="rounded-md border border-border p-2.5">
        <summary className={DETAILS_SUMMARY}>{t("studio.ai.run.technical")}</summary>
        <div className="mt-3 flex flex-col gap-3 text-sm text-text-body">
          <p className="m-0">{t("studio.ai.run.stateStep", { state: humanize(run.state), step: humanize(run.step) })}</p>
          <p className="m-0">{t("studio.ai.run.counts", { turns: run.turn_count, maxTurns: run.max_turns, repairs: run.repair_count, maxRepairs: run.max_repairs })}</p>
          {run.error_detail && <p className="m-0 break-words">{run.error_detail}</p>}
          <RunEntries title={t("studio.ai.run.issues")} entries={run.issues} empty={t("studio.ai.run.noIssues")} />
          <RunEntries title={t("studio.ai.run.activity")} entries={run.changes} empty={t("studio.ai.run.noActivity")} />
          {Object.keys(run.usage).length > 0 && <dl className="m-0 flex flex-col gap-1">{formatRunEntry(run.usage)}</dl>}
        </div>
      </details>
      {confirmCancel && <ConfirmDialog title={t("studio.ai.run.cancelTitle")} confirmLabel={t("studio.ai.run.cancel")} cancelLabel={t("common.cancel")}
        pending={busy} message={t("studio.ai.run.cancelMessage")}
        onCancel={() => setConfirmCancel(false)} onConfirm={() => void mutate(() => changeAIRun(api, projectId, run.id, "cancel"))}
      />}
    </>}
  </Section>;
}
