import { useId, useState } from "react";
import { Icons } from "@/components/app/icons";
import { Field } from "@/components/app/Field";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Section } from "@/components/app/Section";
import { Button } from "@/components/ui/button";
import { useLocale, useT, type MessageKey } from "@/i18n";
import { jobStepLabel } from "@/i18n/engine";
import { formatUtc } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { JobProgress } from "@/lib/ui/JobProgress";
import { toApiError, useResource } from "@/lib/use-resource";
import { jobStateLabel } from "@/features/jobs/states";
import { getTools, getYtDlpVersions, rollbackYtDlp, updateYtDlp } from "./api";
import { useJobEnds, useJobEntries } from "./job-progress";

const ROLLBACK_COPY: Record<string, MessageKey> = {
  TOOL_UPDATE_IN_PROGRESS: "settings.tools.rollbackErrors.TOOL_UPDATE_IN_PROGRESS",
  TOOL_ROLLBACK_UNAVAILABLE: "settings.tools.rollbackErrors.TOOL_ROLLBACK_UNAVAILABLE",
  TOOL_SMOKE_TEST_FAILED: "settings.tools.rollbackErrors.TOOL_SMOKE_TEST_FAILED",
};

/** yt-dlp version, update (a job tracked by events) and rollback. */
export function ToolsSection() {
  const t = useT();
  const { locale } = useLocale();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => getTools(api), [api, generation]);
  const versions = useResource(() => getYtDlpVersions(api), [api, generation]);
  const [picked, setPicked] = useState("");
  const versionId = useId();
  const [startedJob, setStartedJob] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [note, setNote] = useState<MessageKey | null>(null);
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
    if (state === "completed") { setPicked(""); notify(t("settings.toasts.toolUpdated")); }
    if (state === "failed") notify(t("settings.toasts.toolFailed"), "error");
    void res.reload();
    void versions.reload();
  }, () => void reconcile());

  async function reconcile() {
    const observed = startedJob;
    const data = await res.reloadAndGet();
    // Only an accepted authoritative response may replace the local POST overlay.
    // A newer POST that completed during this request keeps its own job ID.
    if (data && observed) setStartedJob((current) => current === observed ? data.ytdlp.update_job?.id ?? null : current);
  }

  const running = jobId !== null;
  async function update(version?: string) {
    setBusy(true); setError(null); setNote(null); setFailed(false);
    try { const { job_id } = await updateYtDlp(api, version); setStartedJob(job_id); }
    catch (e) { setError(toApiError(e)); }
    finally { setBusy(false); }
  }
  async function rollback() {
    setBusy(true); setError(null); setNote(null); setFailed(false);
    try { res.setData(await rollbackYtDlp(api)); setPicked(""); void versions.reload(); notify(t("settings.toasts.toolRolledBack")); }
    catch (e) {
      const err = toApiError(e);
      const copy = isApiError(err) && Object.prototype.hasOwnProperty.call(ROLLBACK_COPY, err.code) ? ROLLBACK_COPY[err.code] : undefined;
      if (copy) setNote(copy); else setError(err);
    } finally { setBusy(false); }
  }
  const state = entry?.state ?? (ytdlp?.update_job?.id === jobId ? ytdlp?.update_job?.state : undefined);
  const updating = t("settings.tools.updating", { state: jobStateLabel(state ?? "queued"), step: entry?.step ? ` · ${jobStepLabel(t, entry.step)}` : "" });
  const version = (v: string) => <span className="font-mono text-base text-text">{v}</span>;
  return <Section icon={Icons.tools} title={t("settings.tools.title")}>
    <p className="text-base text-muted">{t("settings.tools.description")}</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {ytdlp && <dl className="grid grid-cols-3 gap-x-6 gap-y-2">
      <div className="flex flex-col gap-0.5"><dt className="text-sm text-muted">{t("settings.tools.activeVersion")}</dt>
        <dd className="text-base text-text">{ytdlp.active ? version(ytdlp.active.version) : t("settings.tools.notInstalled")}</dd></div>
      {ytdlp.active && <div className="flex flex-col gap-0.5"><dt className="text-sm text-muted">{t("settings.tools.installed")}</dt>
        <dd className="text-base text-text">{formatUtc(ytdlp.active.installed_at, locale)}</dd></div>}
      <div className="flex flex-col gap-0.5"><dt className="text-sm text-muted">{t("settings.tools.previousVersion")}</dt>
        <dd className="text-base text-text">{ytdlp.previous ? version(ytdlp.previous.version) : t("common.screens.none")}</dd></div>
    </dl>}
    {running && <div role="group" aria-label={t("settings.tools.progressGroup")}>
      <JobProgress label={t("settings.tools.progress")} detail={updating} progress={entry?.state === "running" ? entry.progress : null} />
    </div>}
    {failed && !running && <p className="text-base text-warn" role="status">{t("settings.tools.updateFailed")}</p>}
    {note && <p className="text-base text-warn" role="status">{t(note)}</p>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {ytdlp && <div className="flex flex-wrap items-center gap-2">
      <Button type="button" disabled={busy || running} onClick={() => void update()}><Icons.download aria-hidden="true" />{t("settings.tools.update")}</Button>
      {ytdlp.previous && <Button type="button" variant="outline" disabled={busy || running} onClick={() => void rollback()}><Icons.undo aria-hidden="true" />{t("settings.tools.rollback", { version: ytdlp.previous.version })}</Button>}
    </div>}
    {ytdlp && <Field label={t("settings.tools.otherVersion")} htmlFor={versionId}
      help={versions.data && !versions.data.online ? t("settings.tools.versionsOffline") : t("settings.tools.otherVersionHelp")}>
      <div className="flex items-center gap-2">
        <div className="w-72"><NativeSelect id={versionId} aria-describedby={`${versionId}-help`} value={picked} disabled={busy || running || !versions.data} onChange={(e) => setPicked(e.target.value)}>
          <option value="">{versions.loading && !versions.data ? t("settings.tools.versionsLoading") : t("settings.tools.pickVersion")}</option>
          {(versions.data?.versions ?? []).map((v) => <option key={v.version} value={v.version} disabled={v.is_active}>
            {v.version}{v.is_active ? ` · ${t("settings.tools.versionActive")}` : v.installed ? ` · ${t("settings.tools.versionInstalled")}` : ""}
          </option>)}
        </NativeSelect></div>
        <Button type="button" variant="outline" disabled={busy || running || picked === ""} onClick={() => void update(picked)}>{t("settings.tools.useVersion")}</Button>
      </div>
    </Field>}
    <ErrorBanner error={versions.error} onRetry={() => void versions.reload()} />
  </Section>;
}
