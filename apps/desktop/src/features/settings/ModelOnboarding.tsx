import { useEffect, useId, useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useLocale, useT } from "@/i18n";
import { engineText, errorMessage, jobStepLabel } from "@/i18n/engine";
import { formatBytes } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource, toApiError } from "@/lib/use-resource";
import { notify } from "@/lib/ui/notifications";
import { JobProgress } from "@/lib/ui/JobProgress";
import { getHealth, getProviderSettings, installModel, listModels } from "./api";
import { useJobEntries, useJobEnds } from "./job-progress";
import { useModelInstallStore } from "./model-install-store";

const CONSENT_KEY = "frameflow.model-onboarding.v1";
export function ModelOnboarding() {
  const t = useT();
  const { locale } = useLocale();
  const ackId = useId();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listModels(api), [api, generation]);
  const readiness = useResource(() => getHealth(api), [api, generation]);
  const providers = useResource(() => getProviderSettings(api), [api, generation]);
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(CONSENT_KEY) === "seen");
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const started = useModelInstallStore((s) => s.jobs);
  const models = res.data ?? [];
  const recommended = models.filter((m) => m.default && m.installable !== false && m.status !== "installed" && !m.install_job_id && !started[m.model_id]);
  const ids = [...new Set([...Object.values(started), ...models.flatMap((m) => m.install_job_id ? [m.install_job_id] : [])])];
  const entries = useJobEntries(ids);
  const active = ids.filter((id) => !["completed", "failed", "cancelled"].includes(entries[id]?.state ?? "queued"));
  const reloadHealth = readiness.reload;
  const reloadModels = res.reload;
  const runtime = readiness.data?.local_runtime;
  const installingRuntime = runtime?.status === "installing";
  useEffect(() => {
    if ((readiness.data?.probes_complete && !installingRuntime) || readiness.error) return;
    const timer = setInterval(() => { void reloadHealth(); void reloadModels(); }, 1500);
    return () => clearInterval(timer);
  }, [readiness.data?.probes_complete, installingRuntime, readiness.error, reloadHealth, reloadModels]);
  async function retryRuntime() {
    if (busy) return;
    setBusy(true);
    try {
      await api.post("/local-runtime/retry");
      await readiness.reload();
    } catch (e) {
      const err = toApiError(e);
      notify(errorMessage(t, err.code, err.message), "error");
    } finally { setBusy(false); }
  }
  async function reconcile() {
    const observed = useModelInstallStore.getState().jobs;
    const latest = await res.reloadAndGet();
    if (!latest) return;
    for (const [modelId, jobId] of Object.entries(observed)) {
      if (useModelInstallStore.getState().jobs[modelId] !== jobId) continue;
      const model = latest.find((m) => m.model_id === modelId);
      if (model && !model.install_job_id) useModelInstallStore.getState().forget(jobId);
      else if (model?.install_job_id && model.install_job_id !== jobId) useModelInstallStore.getState().track(modelId, model.install_job_id);
    }
  }
  useJobEnds(ids, (id, state) => {
    const modelId = Object.entries(useModelInstallStore.getState().jobs).find(([, jobId]) => jobId === id)?.[0]
      ?? models.find((m) => m.install_job_id === id)?.model_id;
    useModelInstallStore.getState().forget(id);
    void res.reloadAndGet().then((latest) => {
      if (state !== "failed") return;
      const model = latest?.find((m) => m.model_id === modelId);
      const reason = model?.unavailable_reason || model?.install_error_detail;
      notify(reason ? `${modelId}: ${engineText(t, reason)}` : t("settings.onboarding.notify.failed"), "error");
    });
    if (state === "completed") notify(t("settings.onboarding.notify.installed"));
  }, () => void reconcile());
  useEffect(() => {
    if (!active.length) return;
    const timer = setInterval(() => { void reconcile(); }, 5000);
    return () => clearInterval(timer);
    // Reconcile reads the latest tracked jobs; only the stable loader and active count own the timer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active.length, res.reloadAndGet]);
  const close = () => { setDismissed(true); localStorage.setItem(CONSENT_KEY, "seen"); };
  async function install() {
    setBusy(true);
    try {
      // A second window or a background install may have changed readiness while
      // consent was open. Never issue an install from that stale list.
      const latest = await listModels(api);
      const missing = recommended.filter((m) => latest.some((live) => live.model_id === m.model_id && live.installable !== false && live.status !== "installed" && !live.install_job_id));
      for (const m of missing) {
        if (/NC|non.?commercial/i.test(m.license)) localStorage.setItem(`frameflow.model-license:${m.model_id}:${m.version}`, "accepted");
        const r = await installModel(api, m.model_id);
        if (r.job_id) useModelInstallStore.getState().track(m.model_id, r.job_id);
      }
      close(); await res.reload(); notify(t(missing.length ? "settings.onboarding.notify.started" : "settings.onboarding.notify.alreadyInstalled"));
    } catch (e) { const err = toApiError(e); notify(errorMessage(t, err.code, err.message), "error"); }
    finally { setBusy(false); }
  }
  const needsAck = recommended.some((m) => /NC|non.?commercial/i.test(m.license));
  const open = !dismissed && !!readiness.data?.probes_complete && !res.loading && !providers.loading && !res.error && recommended.length > 0;
  const installed = models.filter((m) => m.status === "installed").length;
  const first = active.length > 0 ? entries[active[0]] : undefined;
  return <>
    <Dialog open={open} onOpenChange={(next) => { if (!next && !busy) close(); }}>
      <DialogContent showCloseButton={false} onInteractOutside={(event) => event.preventDefault()}>
        <DialogHeader>
          <DialogTitle>{t("settings.onboarding.title")}</DialogTitle>
          <DialogDescription>{t("settings.onboarding.intro")}</DialogDescription>
        </DialogHeader>
        {installed > 0 && <p className="text-sm text-muted">{t.plural("settings.onboarding.alreadyInstalled", installed)}</p>}
        {providers.data?.providers.filter((p) => p.capabilities.local && p.availability?.available).map((p) => <p key={p.provider_id} className="text-sm text-muted">{t("settings.onboarding.providerReady", { provider: p.provider_id })}</p>)}
        <ul className="flex flex-col gap-1 rounded-lg border border-border bg-surface-2 p-3 text-base text-text">
          {recommended.map((m) => <li key={m.model_id} className="font-mono">{t("settings.onboarding.item", { model: m.model_id, size: formatBytes(m.size_bytes, locale), license: m.license })}</li>)}
        </ul>
        {needsAck && <div className="flex items-start gap-2">
          <Checkbox id={ackId} className="mt-0.5" checked={ack} disabled={busy} onCheckedChange={(c) => setAck(c === true)} />
          <label htmlFor={ackId} className="text-base text-text">{t("settings.onboarding.license")}</label>
        </div>}
        <p className="text-sm text-muted">{t("settings.onboarding.note")}</p>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={close}>{t("settings.onboarding.later")}</Button>
          <Button type="button" disabled={busy || (needsAck && !ack)} aria-busy={busy || undefined} onClick={() => void install()}>
            {busy ? t("settings.onboarding.starting") : t("settings.onboarding.install")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
    {(active.length > 0 || installingRuntime || runtime?.status === "failed") && <aside aria-label={t("settings.onboarding.progressRegion")}
      className="fixed right-4 bottom-4 z-90 flex w-80 flex-col gap-2 rounded-lg border border-border bg-surface p-4 shadow-md">
      {installingRuntime && <p role="status" className="text-sm text-muted">{t("settings.onboarding.runtimeInstalling")}</p>}
      {runtime?.status === "failed" && <div role="alert" className="flex flex-col gap-2 text-sm">
        <p className="text-danger">{t("settings.onboarding.runtimeFailed")}</p>
        {runtime.detail && <p className="select-text break-words text-muted">{runtime.detail}</p>}
        <Button type="button" size="sm" disabled={busy} onClick={() => void retryRuntime()}>{t("settings.onboarding.runtimeRetry")}</Button>
      </div>}
      {active.length > 0 && <>
      <Link to="/settings?section=models" className="text-base font-semibold text-accent-strong hover:underline">{t.plural("settings.onboarding.installing", active.length)}</Link>
      <JobProgress label={first?.step ? jobStepLabel(t, first.step) : t("settings.onboarding.queued")} progress={first?.state === "running" ? first.progress : null} startedAt={first?.startedAt} />
      </>}
    </aside>}
  </>;
}
