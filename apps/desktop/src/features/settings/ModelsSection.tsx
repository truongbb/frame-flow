import { useEffect, useId, useState } from "react";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { hasMessage, useLocale, useT, type MessageKey } from "@/i18n";
import { engineText, errorMessage, jobStepLabel } from "@/i18n/engine";
import { formatBytes, formatUtc } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import { ApiError } from "@/lib/api/errors";
import type { ModelState } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { JobProgress } from "@/lib/ui/JobProgress";
import { toApiError, useResource } from "@/lib/use-resource";
import { jobStateLabel } from "@/features/jobs/states";
import type { JobEntry } from "@/features/jobs/sync-store";
import { installModel, listModels, uninstallModel } from "./api";
import { useJobEnds, useJobEntries } from "./job-progress";
import { useModelInstallStore } from "./model-install-store";

const AREAS: { area: ModelState["area"]; label: MessageKey; title: MessageKey }[] = [
  { area: "tts", label: "settings.models.areas.tts.label", title: "settings.models.areas.tts.title" },
  { area: "ocr", label: "settings.models.areas.ocr.label", title: "settings.models.areas.ocr.title" },
  { area: "asr", label: "settings.models.areas.asr.label", title: "settings.models.areas.asr.title" },
  { area: "separation", label: "settings.models.areas.separation.label", title: "settings.models.areas.separation.title" },
];
const STATUS: Record<ModelState["status"], { key: MessageKey; tone: "neutral" | "ok" | "danger" }> = {
  installed: { key: "settings.models.status.installed", tone: "ok" },
  corrupt: { key: "settings.models.status.corrupt", tone: "danger" },
  not_installed: { key: "settings.models.status.not_installed", tone: "neutral" },
};

/** A status outside the API union is shown as received, in a neutral badge. */
function statusOf(status: string): { key: MessageKey | null; tone: "neutral" | "ok" | "danger"; raw: string } {
  return Object.prototype.hasOwnProperty.call(STATUS, status) ? { ...STATUS[status as ModelState["status"]], raw: status } : { key: null, tone: "neutral", raw: status };
}

function ModelRow({ model, jobId, entry, failed, busy, onInstall, onUninstall }: {
  model: ModelState; jobId: string | null; entry: JobEntry | undefined; failed: boolean; busy: boolean; onInstall(): void; onUninstall(): void;
}) {
  const t = useT();
  const { locale } = useLocale();
  const checkboxId = useId();
  const installing = jobId !== null;
  const nonCommercial = model.area === "tts" && /NC|non.?commercial/i.test(model.license);
  const licenseKey = `frameflow.model-license:${model.model_id}:${model.version}`;
  const [acknowledged, setAcknowledged] = useState(() => localStorage.getItem(licenseKey) === "accepted");
  const status = statusOf(model.status);
  const installingText = t("settings.models.installing", { state: jobStateLabel(entry?.state ?? "queued"), step: entry?.step ? ` · ${jobStepLabel(t, entry.step)}` : "" });
  const blocked = busy || (nonCommercial && !acknowledged);
  return <div role="group" aria-label={t("settings.models.row", { id: model.model_id })} className="flex items-start gap-4 rounded-lg border border-border p-4">
    <div className="flex min-w-0 flex-1 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="font-mono text-base font-semibold text-text-strong">{model.model_id}</strong>
        {model.default && <StatusBadge tone="accent">{t("common.screens.default")}</StatusBadge>}
        {!installing && <StatusBadge tone={status.tone}>{status.key ? t(status.key) : status.raw}</StatusBadge>}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted">
        <span>{model.backend}</span><span>{t("settings.models.version", { version: model.version })}</span><span>{formatBytes(model.size_bytes, locale)}</span><span>{model.license}</span>
        {model.status === "installed" && !installing && model.installed_at && <span>{formatUtc(model.installed_at, locale)}</span>}
      </div>
      {installing && <JobProgress label={t("settings.models.installProgress", { id: model.model_id })} detail={installingText}
        progress={entry?.state === "running" ? entry.progress : null} startedAt={entry?.startedAt} />}
      {nonCommercial && <div className="flex items-start gap-2">
        <Checkbox id={checkboxId} className="mt-0.5" checked={acknowledged}
          onCheckedChange={(c) => { const next = c === true; setAcknowledged(next); localStorage.setItem(licenseKey, next ? "accepted" : ""); }} />
        <label htmlFor={checkboxId} className="text-base text-text">{t("settings.models.license", { license: model.license })}</label>
      </div>}
      {!installing && model.installable === false && model.unavailable_reason && (
        <p className="text-sm text-danger">{engineText(t, model.unavailable_reason)}</p>
      )}
      {(failed || model.install_error_code || model.install_error_detail) && !installing && model.installable !== false && (
        <div role="alert" className="flex flex-col gap-1 text-sm break-words text-danger">
          <p>{t("settings.models.installFailed")}</p>
          {model.install_error_code && <p>{errorMessage(t, model.install_error_code, model.install_error_code)}</p>}
          {model.install_error_detail && <p className="select-text">{engineText(t, model.install_error_detail)}</p>}
          {model.install_error_code && <code className="font-mono select-all">{model.install_error_code}</code>}
        </div>
      )}
    </div>
    {!installing && model.installable !== false && model.status === "not_installed" && <Button type="button" size="sm" disabled={blocked} onClick={onInstall}><Icons.download aria-hidden="true" />{t("settings.models.install")}</Button>}
    {!installing && model.installable !== false && model.status === "corrupt" && <Button type="button" variant="outline" size="sm" disabled={blocked} onClick={onInstall}><Icons.refresh aria-hidden="true" />{t("settings.models.reinstall")}</Button>}
    {!installing && model.status === "installed" && <Button type="button" variant="destructive" size="sm" disabled={busy} onClick={onUninstall}><Icons.delete aria-hidden="true" />{t("settings.models.uninstall")}</Button>}
  </div>;
}

/** Local models by area. Installs are explicit; progress comes from job events and the list is refetched when a job ends. */
export function ModelsSection() {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listModels(api), [api, generation]);
  const [started, setStarted] = useState<Record<string, string>>({});
  const [ended, setEnded] = useState<ReadonlySet<string>>(new Set());
  const [failedModels, setFailedModels] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [removing, setRemoving] = useState<ModelState | null>(null);
  // The dialog fades out after `removing` clears; keep the last model so its message doesn't go blank while it closes.
  const [shownRemoving, setShownRemoving] = useState<ModelState | null>(null);
  if (removing && removing !== shownRemoving) setShownRemoving(removing);
  const { locale } = useLocale();
  const models = res.data ?? [];
  const globallyStarted = useModelInstallStore((s) => s.jobs);
  const installed = res.data ? models.filter((m) => m.status === "installed").map((m) => m.model_id).sort().join(",") : null;
  useEffect(() => { if (installed !== null) useModelInstallStore.setState({ installed }); }, [installed]);

  const jobFor = (m: ModelState): string | null => {
    const id = started[m.model_id] ?? globallyStarted[m.model_id] ?? m.install_job_id ?? null;
    return id && !ended.has(id) ? id : null;
  };
  const ids = models.map(jobFor).filter((id): id is string => id !== null);
  const entries = useJobEntries(ids);
  useJobEnds(ids, (id, state) => {
    const model = models.find((m) => jobFor(m) === id)?.model_id;
    setEnded((s) => new Set(s).add(id));
    if (model) setFailedModels((s) => { const next = new Set(s); if (state === "failed") next.add(model); else next.delete(model); return next; });
    void res.reload();
  }, () => void reconcile());
  useEffect(() => {
    if (!ids.length) return;
    const timer = setInterval(() => { void reconcile(); }, 5000);
    return () => clearInterval(timer);
    // Reconciliation uses the current response/started map; remount the timer on every adopted model list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids.join(","), res.data]);

  async function reconcile() {
    const observed = started;
    const data = await res.reloadAndGet();
    if (!data) return;
    setStarted((current) => {
      const next = { ...current };
      for (const [modelId, jobId] of Object.entries(observed)) {
        if (current[modelId] !== jobId) continue;
        const authoritative = data.find((m) => m.model_id === modelId)?.install_job_id;
        if (authoritative) next[modelId] = authoritative;
        else delete next[modelId];
      }
      return next;
    });
  }

  async function install(modelId: string) {
    setBusy(modelId); setError(null);
    setFailedModels((s) => { const next = new Set(s); next.delete(modelId); return next; });
    try {
      const r = await installModel(api, modelId);
      if (r.status === "installed" || !r.job_id) await res.reload();
      else { const jobId = r.job_id; setStarted((s) => ({ ...s, [modelId]: jobId })); }
      if (r.job_id) useModelInstallStore.getState().track(modelId, r.job_id);
    } catch (e) { setError(toApiError(e)); }
    finally { setBusy(null); }
  }
  async function uninstall(model: ModelState) {
    setBusy(model.model_id); setError(null);
    try {
      const next = await uninstallModel(api, model.model_id);
      res.setData((current) => (current ?? []).map((m) => (m.model_id === next.model_id ? next : m)));
      notify(t("settings.toasts.modelRemoved", { id: model.model_id }));
    } catch (e) {
      const err = toApiError(e);
      setError(err.status === 409 ? new ApiError(t("settings.models.uninstallInUse", { id: model.model_id }), { status: 0, code: "INTERNAL_ERROR" }) : err);
    } finally { setBusy(null); setRemoving(null); }
  }
  const areaEffect = (area: string): string => {
    const key = `settings.models.uninstallEffect.${area}`;
    return hasMessage(key) ? t(key) : "";
  };
  return <Section icon={Icons.models} title={t("settings.models.title")}>
    <p className="text-base text-muted">{t("settings.models.description")}</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {res.data && models.length === 0 && <p className="text-base text-muted">{t("settings.models.empty")}</p>}
    {AREAS.map(({ area, label, title }) => {
      const group = models.filter((m) => m.area === area);
      if (group.length === 0) return null;
      return <div key={area} role="group" aria-label={t("settings.models.group", { area: t(label) })} className="flex flex-col gap-2">
        <h3 className="text-base font-semibold text-text-strong">{t(title)}</h3>
        {group.map((m) => {
          const jobId = jobFor(m);
          return <ModelRow key={`${m.model_id}:${m.version}`} model={m} jobId={jobId} entry={jobId ? entries[jobId] : undefined} failed={failedModels.has(m.model_id)}
            busy={busy !== null} onInstall={() => void install(m.model_id)} onUninstall={() => setRemoving(m)} />;
        })}
      </div>;
    })}
    <ConfirmDialog open={removing !== null} title={t("settings.models.uninstallTitle")} confirmLabel={t("settings.models.uninstall")} pending={busy !== null}
      message={shownRemoving ? t("settings.models.uninstallMessage", { id: shownRemoving.model_id, size: formatBytes(shownRemoving.size_bytes, locale), effect: areaEffect(shownRemoving.area) }) : ""}
      onCancel={() => setRemoving(null)} onConfirm={() => { if (removing) void uninstall(removing); }} />
  </Section>;
}
