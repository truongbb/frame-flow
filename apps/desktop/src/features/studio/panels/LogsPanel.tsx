import { useEffect, useId, useState } from "react";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { hasMessage, useLocale, useT, type Locale, type T } from "@/i18n";
import { errorMessage, jobKindLabel, jobStateLabel, jobStepLabel } from "@/i18n/engine";
import { formatDateTime, formatDurationMs } from "@/i18n/format";
import { useGeneration } from "@/lib/api/context";
import type { JobView, SourceLogs } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { getSourceLogs } from "@/features/sources/api";
import { useStudioContext } from "../StudioContext";

const POLL_MS = 3000;
const PROBLEM_LEVELS = new Set(["ERROR", "CRITICAL", "WARNING"]);
type LogEntry = SourceLogs["entries"][number];

function time(iso: string | null, locale: Locale): string {
  return iso ? formatDateTime(iso, locale) : "—";
}

/** Run time between two instants; `—` when either is missing or not a date. */
function duration(from: string | null, to: string | null, locale: Locale): string {
  const ms = from && to ? Date.parse(to) - Date.parse(from) : null;
  return formatDurationMs(ms !== null && Number.isFinite(ms) && ms >= 0 ? ms : null, locale);
}

/** Python logging level names; unknown levels are shown as received. */
function levelLabel(t: T, level: string): string {
  const key = `studio.logs.levels.${level}`;
  return hasMessage(key) ? t(key) : level;
}

function JobRun({ job }: { job: JobView }) {
  const t = useT();
  const { locale } = useLocale();
  return (
    <details className="group rounded-md border border-border" open={job.state === "failed" || job.state === "waiting_review"}>
      <summary className="flex cursor-pointer flex-wrap items-baseline gap-x-2 gap-y-0.5 px-2 py-1.5 text-sm">
        <strong className="font-semibold text-text-strong">{jobKindLabel(t, job.kind)}</strong>
        <span className={job.state === "failed" ? "text-danger" : "text-muted-strong"}>{jobStateLabel(t, job.state)}</span>
        <time className="ml-auto text-xs text-muted" dateTime={job.updated_at}>{time(job.updated_at, locale)}</time>
      </summary>
      <div className="flex flex-col gap-1 border-t border-border px-2 py-1.5 text-xs text-muted-strong">
        {job.step ? <p>{t("studio.logs.step", { step: jobStepLabel(t, job.step) })}</p> : null}
        <p>{t("studio.logs.times", { started: time(job.started_at, locale), finished: time(job.finished_at, locale) })}</p>
        <p>{t("studio.logs.duration", { duration: duration(job.started_at, job.finished_at, locale) })}</p>
        {job.error_code ? (
          <p className="text-danger">
            <strong className="font-semibold">{errorMessage(t, job.error_code, job.error_code)}</strong>
            {job.error_detail ? ` · ${job.error_detail}` : null}
            {hasMessage(`errors.${job.error_code}`) ? <code className="ml-1 font-mono opacity-70">{job.error_code}</code> : null}
          </p>
        ) : null}
        {job.attempt_history.map((attempt) => (
          <p key={attempt.id}>
            {t("studio.logs.attempt", {
              n: attempt.attempt_number,
              state: jobStateLabel(t, attempt.state),
              time: time(attempt.started_at, locale),
              duration: duration(attempt.started_at, attempt.finished_at, locale),
            })}
            {attempt.error_code ? ` · ${errorMessage(t, attempt.error_code, attempt.error_code)}` : null}
            {attempt.error_code && hasMessage(`errors.${attempt.error_code}`) ? <code className="ml-1 font-mono opacity-70">{attempt.error_code}</code> : null}
          </p>
        ))}
      </div>
    </details>
  );
}

function LogLine({ entry }: { entry: LogEntry }) {
  const t = useT();
  const { locale } = useLocale();
  const tone = entry.level === "WARNING" ? "text-warn" : PROBLEM_LEVELS.has(entry.level) ? "text-danger" : "text-muted-strong";
  return (
    <li data-level={entry.level} className="flex flex-col gap-0.5 border-b border-border px-2 py-1.5 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted">
        <time dateTime={entry.timestamp}>{time(entry.timestamp, locale)}</time>
        <span className={`font-semibold ${tone}`}>{levelLabel(t, entry.level)}</span>
        <span>{t("studio.logs.entryJob", { kind: jobKindLabel(t, entry.kind), attempt: entry.attempt })}</span>
      </div>
      <pre className="m-0 font-mono text-xs break-words whitespace-pre-wrap text-text">{entry.message}</pre>
    </li>
  );
}

/** The video's step history and run log. Read-only, so it stays usable while the studio is locked or busy. */
export function LogsPanel() {
  const t = useT();
  const { api, projectId, sourceId, panel } = useStudioContext();
  const generation = useGeneration();
  const logs = useResource(() => getSourceLogs(api, projectId, sourceId), [api, generation, projectId, sourceId]);
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [manualReload, setManualReload] = useState(false);
  const autoRefreshId = useId();
  const errorsOnlyId = useId();
  const reload = logs.reload;
  const open = panel === "logs";
  // Restart the interval after each load, so a slow response is never overlapped by the next tick.
  useEffect(() => {
    if (!autoRefresh || !open || logs.loading) return;
    const timer = window.setInterval(() => { if (document.visibilityState !== "hidden") void reload(); }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [autoRefresh, open, logs.loading, logs.data, logs.error, reload]);
  // Refresh is never `disabled`: that would take keyboard focus away on every auto-refresh. A click while a load is in
  // flight is ignored; only a manual reload marks the button unavailable.
  const refresh = () => {
    if (logs.loading) return;
    setManualReload(true);
    void reload().finally(() => setManualReload(false));
  };
  const entries = logs.data?.entries.filter((entry) => !errorsOnly || PROBLEM_LEVELS.has(entry.level)) ?? [];

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2">
        <Switch id={autoRefreshId} checked={autoRefresh} onCheckedChange={setAutoRefresh} />
        <label htmlFor={autoRefreshId} className="text-sm text-text-strong">{t("studio.logs.autoRefresh")}</label>
        <IconButton className="ml-auto aria-disabled:opacity-50" icon={Icons.refresh} label="studio.logs.refresh" size="sm"
          aria-disabled={manualReload || undefined} onClick={refresh} />
      </div>
      <ErrorBanner error={logs.error} />
      {logs.loading && !logs.data ? <p role="status" className="text-sm text-muted-strong">{t("studio.logs.loading")}</p> : null}
      {logs.data ? (
        <>
          <Section icon={Icons.approve} title={t("studio.logs.steps")}>
            {logs.data.jobs.length === 0
              ? <p className="text-sm text-muted">{t("studio.logs.noSteps")}</p>
              : <div className="flex flex-col gap-2">{logs.data.jobs.map((job) => <JobRun key={job.id} job={job} />)}</div>}
          </Section>
          <Section icon={Icons.logs} title={t("studio.logs.runLog")} actions={
            <div className="flex items-center gap-1.5">
              <Checkbox id={errorsOnlyId} checked={errorsOnly} onCheckedChange={(v) => setErrorsOnly(v === true)} />
              <label htmlFor={errorsOnlyId} className="text-sm text-text-strong">{t("studio.logs.errorsOnly")}</label>
            </div>
          }>
            <p className="text-sm text-muted">{t("studio.logs.help")}</p>
            {logs.data.truncated ? <p className="text-sm text-muted">{t("studio.logs.truncated")}</p> : null}
            <div role="region" aria-label={t("studio.logs.logRegion")} tabIndex={0}
              className="max-h-96 overflow-y-auto rounded-md border border-border outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
              {entries.length === 0
                ? <p className="p-2 text-sm text-muted">{t(errorsOnly ? "studio.logs.noProblems" : "studio.logs.noEntries")}</p>
                : <ol aria-label={t("studio.logs.entries")} className="m-0 list-none p-0">{entries.map((entry) => <LogLine key={entry.id} entry={entry} />)}</ol>}
            </div>
          </Section>
        </>
      ) : null}
    </div>
  );
}
