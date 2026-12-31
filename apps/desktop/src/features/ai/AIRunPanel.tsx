import { useEffect, useId, useState } from "react";
import { Link } from "react-router";
import type { ApiLike } from "@/lib/api/api-like";
import type { ApiError } from "@/lib/api/errors";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { useT, type T } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { NativeSelect } from "@/components/app/NativeSelect";
import {
  changeAIRun, continueAIRun, getAIRun, listAIRuns, type AIRun, type AIRunState,
} from "./ai-api";
import { AIRunChanges } from "./AIRunChanges";
import { answerDraft, setAnswerDraft, useAnswerDraft } from "./answer-draft";
import { ReviewGuidance } from "./ReviewGuidance";
import { runStateLabel } from "./run-state";
import { retriesUsedNotice, retryNotice } from "./retry-notice";
import type { EditorState } from "@/lib/api/types";

const POLL_MS = 1500;
const TERMINAL = new Set<AIRunState>(["completed", "failed", "cancelled"]);
const PAUSED = new Set<AIRunState>(["waiting_auth", "waiting_quota", "waiting_review"]);
const humanize = (value: string) => value.replaceAll("_", " ");
const settingsLink = "/settings?section=ai-connections";
const LINK = "text-accent-strong underline-offset-4 hover:underline";
const DETAILS_SUMMARY = "cursor-pointer text-sm font-medium text-text";

function formatRunEntry(t: T, entry: Record<string, unknown>) {
  const fields = Object.entries(entry).filter(([, value]) => value !== null && value !== "");
  return fields.map(([key, value]) => <div className="flex flex-col" key={key}>
    <dt className="text-xs text-muted">{humanize(key)}</dt>
    <dd className="m-0 break-words text-sm text-text-body">{typeof value === "object" ? JSON.stringify(value) : engineText(t, String(value))}</dd>
  </div>);
}

function RunEntries({ title, entries, empty }: { title: string; entries: AIRun["issues"]; empty: string }) {
  const t = useT();
  return <div className="flex flex-col gap-1.5">
    <h3 className="m-0 text-sm font-semibold text-text-strong">{title}</h3>
    {entries.length > 0 ? <ul className="m-0 flex list-none flex-col gap-1.5 p-0">{entries.map((entry, i) => <li key={i}
      className="rounded-md border border-border p-2">
      <dl className="m-0 flex flex-col gap-1">{formatRunEntry(t, entry)}</dl>
    </li>)}</ul> : <p className="m-0 text-sm text-muted">{empty}</p>}
  </div>;
}

export function AIRunPanel({
  api, projectId, sourceId, editorRevision, draftBlocked, onRunState, onSourceChange, draftBlockReason, actionsBlocked = false, onSaveDraft, onReviewDraft, editorState, onListenAudio,
}: {
  api: ApiLike;
  projectId: string;
  sourceId: string;
  editorRevision: number;
  draftBlocked: boolean;
  draftBlockReason?: string;
  actionsBlocked?: boolean;
  onSaveDraft?(): void;
  onReviewDraft?(): void;
  onListenAudio?(): void;
  editorState?: EditorState;
  onSourceChange(): void;
  /** The state of the newest run, each time it differs from the last one seen here. */
  onRunState?(state: AIRun["state"]): void;
}) {
  const t = useT();
  const heading = useId();
  const runs = useResource(() => listAIRuns(api, projectId, sourceId), [api, projectId, sourceId]);
  const [selectedId, setSelectedId] = useState("");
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
  const answer = useAnswerDraft(run?.id);
  const resumeLimit = run ? resumeLimits[run.id] ?? Math.min(200,
    run.turn_count >= run.max_turns ? run.max_turns + 20 : run.max_turns) : 20;
  const resumeLimitValid = !!run && Number.isInteger(resumeLimit) && resumeLimit <= 200
    && resumeLimit >= run.max_turns && resumeLimit > run.turn_count;
  const resumeTimeout = run ? resumeTimeouts[run.id] ?? run.request_timeout_s ?? 300 : 300;
  const resumeRepair = run ? resumeRepairs[run.id] ?? Math.min(50,
    run.repair_count >= run.max_repairs ? run.max_repairs + 2 : run.max_repairs) : 5;
  const resumeRepairValid = !!run && Number.isInteger(resumeRepair) && resumeRepair <= 50
    && resumeRepair >= run.max_repairs;
  const retryModel = !!run && !!retryModels[run.id];
  const notice = retryNotice(t, run);
  const retriesUsed = retriesUsedNotice(t, run);
  const canResume = resumeLimitValid && resumeRepairValid && Number.isInteger(resumeTimeout) && resumeTimeout >= 1
    && resumeTimeout <= 300 && run?.step !== "tool_unknown" && (run?.step !== "request_unknown" || retryModel);
  const id = active?.id;
  const setRuns = runs.setData;
  const changeCount = active?.changes.length;
  const activeState = active?.state;
  const observedRunId = active?.id ?? runs.data?.runs[0]?.id;
  const observedState = activeState ?? runs.data?.runs[0]?.state;
  const observedChanges = changeCount ?? runs.data?.runs[0]?.changes.length;

  useEffect(() => {
    if (observedChanges || (observedState && (PAUSED.has(observedState) || TERMINAL.has(observedState)))) onSourceChange();
  }, [observedRunId, observedState, observedChanges, onSourceChange]);

  useEffect(() => {
    if (observedState) onRunState?.(observedState);
  }, [observedRunId, observedState, onRunState]);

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

  async function runAgain() {
    if (busy || active || draftBlocked || actionsBlocked) return;
    // The engine reads the saved video note itself. Sending it again here would
    // duplicate it and could apply a stale note after another window saved it.
    await mutate(() => continueAIRun(api, projectId, sourceId, null));
  }

  // Runs are started from the top bar: until there is one, only a failure to read them is worth showing.
  if (!run) return runs.error && <ErrorBanner error={runs.error} onRetry={() => void runs.reload()} />;
  return <section aria-labelledby={`${heading}-title`} className="flex flex-col gap-3 border-t border-border pt-3">
    <h3 id={`${heading}-title`} className="m-0 text-base font-semibold text-text-strong">{t("studio.ai.run.title")}</h3>
    <ErrorBanner error={runs.error} onRetry={() => void runs.reload()} />
    <ErrorBanner error={pollError} onDismiss={() => setPollError(null)} />
    <ErrorBanner error={actionError} onDismiss={() => setActionError(null)} />
    {draftBlocked && <div className="flex flex-col gap-2 rounded-md border border-warn-border bg-warn-bg p-3 text-sm text-text-body" role="status">
      <p className="m-0">{draftBlockReason ?? t("studio.ai.run.blockedDefault")}</p>
      <div className="flex flex-wrap gap-2">
        {onSaveDraft && <Button type="button" size="sm" disabled={busy} onClick={onSaveDraft}>{t("studio.ai.run.saveDraft")}</Button>}
        {onReviewDraft && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={onReviewDraft}>{t("studio.ai.run.reviewDraft")}</Button>}
      </div>
    </div>}
    {run && <>
      {(runs.data?.runs.length ?? 0) > 1 && <Field label={t("studio.ai.run.history")} htmlFor={`${heading}-history`}>
        <NativeSelect id={`${heading}-history`} value={run.id} disabled={busy} onChange={(e) => setSelectedId(e.target.value)}>
          {runs.data?.runs.map((r) => <option key={r.id} value={r.id}>{runStateLabel(t, r.state)} · {new Date(r.created_at).toLocaleString()}</option>)}
        </NativeSelect>
      </Field>}
      <div className="flex flex-col gap-3">
        <p role="status" className="m-0 text-base"><strong className="font-semibold text-text-strong">{runStateLabel(t, run.state)}</strong></p>
        {notice && <p role="status" className="m-0 text-sm text-text-body">{notice}</p>}
        {retriesUsed && <p role="status" className="m-0 text-sm text-text-body">{retriesUsed}</p>}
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
              <Input id={`${heading}-resume-repairs`} type="number" min={run.max_repairs} max={50} step={1}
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
        {PAUSED.has(run.state) && <Field label={t("studio.ai.run.answer")} htmlFor={`${heading}-answer`} help={t("studio.ai.run.answerHelp")}>
          <Textarea id={`${heading}-answer`} rows={3} maxLength={3500} value={answer} disabled={busy}
            placeholder={t("studio.ai.run.answerPlaceholder")}
            onChange={(e) => setAnswerDraft(run.id, e.target.value)} />
        </Field>}
        <div className="flex flex-wrap items-center gap-2">
          {PAUSED.has(run.state) && <Button type="button" size="sm" disabled={busy || draftBlocked || !canResume} onClick={() =>
            void mutate(async () => {
              const note = answerDraft(run.id).trim();
              const result = await changeAIRun(api, projectId, run.id, "resume", {
                max_turns: resumeLimit, max_repairs: resumeRepair, request_timeout_s: resumeTimeout,
                expected_editor_revision: editorRevision,
                ...(run.step === "request_unknown" && { retry_model_request: retryModel }),
                ...(note && { note }),
              });
              setAnswerDraft(run.id, "");
              return result;
            })
          }><Icons.start aria-hidden="true" />{t("studio.ai.run.resume")}</Button>}
          {!TERMINAL.has(run.state) && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setConfirmCancel(true)}>
            <Icons.cancel aria-hidden="true" />{t("studio.ai.run.cancel")}
          </Button>}
          {run.id === runs.data?.runs[0]?.id && (run.state === "cancelled" || run.state === "failed") && <Button type="button" size="sm"
            disabled={busy || draftBlocked || actionsBlocked || !!active} onClick={() => void runAgain()}>
            <Icons.start aria-hidden="true" />{t("studio.ai.run.runAgain")}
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
          {run.error_detail && <p className="m-0 break-words">{engineText(t, run.error_detail)}</p>}
          <RunEntries title={t("studio.ai.run.issues")} entries={run.issues} empty={t("studio.ai.run.noIssues")} />
          <RunEntries title={t("studio.ai.run.activity")} entries={run.changes} empty={t("studio.ai.run.noActivity")} />
          {Object.keys(run.usage).length > 0 && <dl className="m-0 flex flex-col gap-1">{formatRunEntry(t, run.usage)}</dl>}
        </div>
      </details>
      <ConfirmDialog open={confirmCancel} title={t("studio.ai.run.cancelTitle")} confirmLabel={t("studio.ai.run.cancel")} cancelLabel={t("common.cancel")}
        pending={busy} message={t("studio.ai.run.cancelMessage")}
        onCancel={() => setConfirmCancel(false)} onConfirm={() => void mutate(() => changeAIRun(api, projectId, run.id, "cancel"))}
      />
    </>}
  </section>;
}
