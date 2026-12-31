import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { useLocale, useT, type MessageKey } from "@/i18n";
import { paths } from "@/app/paths";
import { useApi } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError } from "@/lib/use-resource";
import { putAutoMode, type AutoModeSettings, type AutoModeStatus } from "./auto-mode-api";
import { publishAutoMode, useAutoMode } from "./use-auto-mode";

const COUNTS: { key: keyof AutoModeStatus["counts"]; label: MessageKey }[] = [
  { key: "running", label: "settings.autoMode.running" },
  { key: "queued", label: "settings.autoMode.queued" },
  { key: "waiting_quota", label: "settings.autoMode.waitingQuota" },
  { key: "needs_human", label: "settings.autoMode.needsHuman" },
  { key: "gave_up", label: "settings.autoMode.gaveUp" },
];
const ACTION_LABELS: Readonly<Record<string, MessageKey>> = {
  start_source: "settings.autoMode.actionStart",
  retry_job: "settings.autoMode.actionRetryJob",
  retry_ai: "settings.autoMode.actionRetryAi",
  resume_review: "settings.autoMode.actionResumeReview",
  switch_connection: "settings.autoMode.actionSwitchConnection",
  resume_quota: "settings.autoMode.actionResumeQuota",
  export: "settings.autoMode.actionExport",
  queued: "settings.autoMode.queued",
  running: "settings.autoMode.running",
  waiting_quota: "settings.autoMode.waitingQuota",
  needs_human: "settings.autoMode.needsHuman",
  gave_up: "settings.autoMode.gaveUp",
  settings_updated: "settings.autoMode.settingsUpdated",
  active: "settings.autoMode.running",
  quota_wait: "settings.autoMode.waitingQuota",
  retry_wait: "settings.autoMode.queued",
  done: "settings.autoMode.actionCompleted",
  cancelled: "settings.autoMode.detailCancelled",
};
const DETAIL_LABELS: Readonly<Record<string, MessageKey>> = {
  "Automatic retry time limit reached": "settings.autoMode.detailRetryLimit",
  "Automatic action failed; scheduled another attempt": "settings.autoMode.detailRetryScheduled",
  "Work changed before the automatic action; checking again later": "settings.autoMode.detailWorkChanged",
  already_running: "settings.autoMode.detailAlreadyRunning", ai_running: "settings.autoMode.detailAiRunning",
  quota_connection_switch: "settings.autoMode.detailQuotaConnectionSwitch", quota_wait: "settings.autoMode.detailQuotaWait",
  safe_review_resume: "settings.autoMode.detailSafeReviewResume", human_review_required: "settings.autoMode.detailHumanReviewRequired",
  ai_retryable_failure: "settings.autoMode.detailAiRetryableFailure", cancelled: "settings.autoMode.detailCancelled",
  export_completed: "settings.autoMode.detailExportCompleted", job_retryable_failure: "settings.autoMode.detailJobRetryableFailure",
  current_preview: "settings.autoMode.detailCurrentPreview", preview_review_required: "settings.autoMode.detailPreviewReviewRequired",
  job_failure_needs_review: "settings.autoMode.detailJobFailureNeedsReview", source_failure_needs_review: "settings.autoMode.detailSourceFailureNeedsReview",
  human_required: "settings.autoMode.detailHumanRequired", queued_source: "settings.autoMode.detailQueuedSource", source_missing: "settings.autoMode.detailSourceMissing",
};
function detailText(t: ReturnType<typeof useT>, detail: string): string {
  const key = DETAIL_LABELS[detail];
  if (key) return t(key);
  // Stable implementation codes never reach the UI verbatim; human-readable service messages do.
  return /\s/.test(detail) ? detail : t("settings.autoMode.activityUpdated");
}

function AutoModeForm({ saved }: { saved: AutoModeSettings }) {
  const api = useApi();
  const t = useT();
  const id = useId();
  const [enabled, setEnabled] = useState(saved.enabled);
  const [concurrent, setConcurrent] = useState(String(saved.max_concurrent_videos));
  const [hours, setHours] = useState(String(saved.time_limit_hours));
  const [switchConnection, setSwitchConnection] = useState(saved.allow_connection_switch);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const edited = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => {
    if (edited.current) return;
    setEnabled(saved.enabled); setConcurrent(String(saved.max_concurrent_videos)); setHours(String(saved.time_limit_hours)); setSwitchConnection(saved.allow_connection_switch);
  }, [saved]);
  const body: AutoModeSettings = { enabled, max_concurrent_videos: Number(concurrent), time_limit_hours: Number(hours), allow_connection_switch: switchConnection };
  const validConcurrent = /^\d+$/.test(concurrent) && Number(concurrent) >= 1 && Number(concurrent) <= 50;
  const validHours = hours.trim() !== "" && Number.isFinite(Number(hours)) && Number(hours) >= 0.25 && Number(hours) <= 24;
  const dirty = enabled !== saved.enabled || Number(concurrent) !== saved.max_concurrent_videos || Number(hours) !== saved.time_limit_hours || switchConnection !== saved.allow_connection_switch;
  useEffect(() => { edited.current = dirty; }, [dirty]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current || !dirty || !validConcurrent || !validHours) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      publishAutoMode(api, await putAutoMode(api, body));
      edited.current = false;
      notify(t("settings.autoMode.saved"));
    } catch (err) { setError(toApiError(err)); }
    finally { submitting.current = false; setBusy(false); }
  }

  return <form onSubmit={submit} className="flex flex-col gap-4">
    <div className="flex items-center gap-3">
      <Switch id={`${id}-enabled`} type="button" checked={enabled} disabled={busy} aria-describedby={`${id}-enabled-help`}
        onCheckedChange={(checked) => { edited.current = true; setEnabled(checked); }} />
      <label htmlFor={`${id}-enabled`} className="text-base font-medium text-text">{t("settings.autoMode.enabled")}</label>
    </div>
    <p id={`${id}-enabled-help`} className="text-sm text-muted">{t("settings.autoMode.enabledHelp")}</p>
    <div className="grid grid-cols-2 items-start gap-4">
      <Field label={t("settings.autoMode.concurrent")} htmlFor={`${id}-concurrent`} help={t("settings.autoMode.concurrentHelp")}>
        <Input id={`${id}-concurrent`} type="number" min={1} max={50} step={1} value={concurrent} aria-invalid={!validConcurrent} aria-describedby={`${id}-concurrent-help`} disabled={busy} onChange={(event) => { edited.current = true; setConcurrent(event.target.value); }} />
      </Field>
      <Field label={t("settings.autoMode.hours")} htmlFor={`${id}-hours`} help={t("settings.autoMode.hoursHelp")}>
        <Input id={`${id}-hours`} type="number" min={0.25} max={24} step="any" value={hours} aria-invalid={!validHours} aria-describedby={`${id}-hours-help`} disabled={busy} onChange={(event) => { edited.current = true; setHours(event.target.value); }} />
      </Field>
    </div>
    <label className="flex items-center gap-2 text-base text-text">
      <input type="checkbox" className="size-4 accent-accent" checked={switchConnection} disabled={busy} onChange={(event) => { edited.current = true; setSwitchConnection(event.target.checked); }} />
      {t("settings.autoMode.switchConnection")}
    </label>
    <p className="text-sm text-muted">{t("settings.autoMode.switchHelp")}</p>
    <div className="flex items-center gap-3">
      <Button type="submit" size="sm" disabled={busy || !dirty || !validConcurrent || !validHours}>{t("settings.autoMode.save")}</Button>
      {busy && <span role="status" className="text-sm text-muted">{t("common.screens.saving")}</span>}
    </div>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
  </form>;
}

export function AutoModeSection({ active = true }: { active?: boolean }) {
  const t = useT();
  const { locale } = useLocale();
  const resource = useAutoMode(active);
  const data = resource.data;
  const attention = data?.items?.filter((item) => item.state === "gave_up" || item.state === "needs_human") ?? [];
  const when = (value: string) => Number.isNaN(Date.parse(value)) ? value : new Date(value).toLocaleString(locale);
  return <Section icon={Icons.autoRun} title={t("settings.autoMode.title")} actions={<Button type="button" variant="ghost" size="sm" disabled={resource.loading} onClick={() => { void resource.reload(); }}><Icons.refresh aria-hidden="true" />{t("settings.autoMode.refresh")}</Button>}>
    <p className="text-base text-muted">{t("settings.autoMode.description")}</p>
    <ErrorBanner error={resource.error} onRetry={() => { void resource.reload(); }} />
    {resource.loading && !data && !resource.error && <LoadingState label={t("settings.autoMode.loading")} />}
    {data && <>
      <AutoModeForm saved={data.settings} />
      <div className="flex items-center gap-2 border-t border-border pt-4">
        <h3 className="text-base font-semibold text-text-strong">{t("settings.autoMode.summary")}</h3>
        <StatusBadge tone={data.settings.enabled ? "ok" : "neutral"}>{t(data.settings.enabled ? "settings.autoMode.on" : "settings.autoMode.off")}</StatusBadge>
      </div>
      <dl className="grid grid-cols-5 gap-3">{COUNTS.map(({ key, label }) => <div key={key}><dt className="text-sm text-muted">{t(label)}</dt><dd className="text-md font-semibold tabular-nums text-text">{data.counts[key]}</dd></div>)}</dl>
      {data.next_resume_at && <p className="text-sm text-muted">{t("settings.autoMode.nextResume", { when: when(data.next_resume_at) })}</p>}
      <h3 className="text-base font-semibold text-text-strong">{t("settings.autoMode.recentActions")}</h3>
      {data.recent_actions.length === 0 ? <p className="text-sm text-muted">{t("settings.autoMode.noActions")}</p> : <ol className="flex max-h-80 flex-col gap-3 overflow-auto">{data.recent_actions.map((action) => <li key={action.id} className="flex flex-col gap-1 border-b border-border pb-2 text-sm last:border-0">
        <div className="flex items-baseline justify-between gap-3"><span className="font-medium text-text">{t(ACTION_LABELS[action.action] ?? "settings.autoMode.activityUpdated")}</span><time dateTime={action.at} className="shrink-0 text-xs text-muted">{when(action.at)}</time></div>
        {action.detail && <p className="break-words text-muted">{detailText(t, action.detail)}</p>}
        {action.project_id && action.source_id && <Link className="self-start text-accent-strong hover:underline" to={paths.source(action.project_id, action.source_id)}>{t("settings.autoMode.openVideo")}</Link>}
      </li>)}</ol>}
      {attention.length > 0 && <>
        <h3 className="text-base font-semibold text-text-strong">{t("settings.autoMode.items")}</h3>
        <ul className="flex flex-col gap-2">{attention.map((item) => <li key={item.id} className="flex items-center justify-between gap-3 text-sm">
          <span className="text-muted">{item.detail ? detailText(t, item.detail) : t("settings.autoMode.needsHuman")}</span><StatusBadge tone={item.state === "needs_human" ? "warn" : "neutral"}>{t(item.state === "needs_human" ? "settings.autoMode.needsHuman" : "settings.autoMode.gaveUp")}</StatusBadge>
          {item.project_id && item.source_id && <Link className="text-accent-strong hover:underline" to={paths.source(item.project_id, item.source_id)}>{t("settings.autoMode.openVideo")}</Link>}
        </li>)}</ul>
      </>}
      {data.counts.needs_human + data.counts.gave_up > 0 && attention.length === 0 && <p className="text-sm text-muted" role="status">{t("settings.autoMode.itemsUnavailable")}</p>}
    </>}
  </Section>;
}
