import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource, toApiError } from "@/lib/use-resource";
import { notify } from "@/lib/ui/notifications";
import { JobProgress } from "@/lib/ui/JobProgress";
import { formatBytes } from "@/lib/format";
import { getHealth, getMlRuntime, getProviderSettings, installMlRuntime, installModel, listModels, ML_RUNTIME_NEEDS_INSTALL } from "./api";
import { useConnectionStore } from "@/lib/connection-store";
import { useMlRuntimeSession } from "./ml-runtime-store";
import { useJobEntries, useJobEnds } from "./job-progress";
import { useModelInstallStore } from "./model-install-store";

const CONSENT_KEY = "frameflow.model-onboarding.v1";
export function ModelOnboarding() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listModels(api), [api, generation]);
  const readiness = useResource(() => getHealth(api), [api, generation]);
  const providers = useResource(() => getProviderSettings(api), [api, generation]);
  // An engine without the runtime route (or any error) means there is nothing to offer.
  const runtime = useResource(() => getMlRuntime(api).catch(() => null), [api, generation]);
  // Component state, not storage: "Later" lasts for this launch and the prompt returns next launch.
  const [runtimeDismissed, setRuntimeDismissed] = useState(false);
  const trackedRuntimeJob = useMlRuntimeSession((s) => s.jobId);
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(CONSENT_KEY) === "seen");
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const started = useModelInstallStore((s) => s.jobs);
  const models = res.data ?? [];
  const recommended = models.filter((m) => m.default && m.status !== "installed" && !m.install_job_id && !started[m.model_id]);
  const ids = [...new Set([...Object.values(started), ...models.flatMap((m) => m.install_job_id ? [m.install_job_id] : [])])];
  const entries = useJobEntries(ids);
  const active = ids.filter((id) => !["completed", "failed", "cancelled"].includes(entries[id]?.state ?? "queued"));
  const rt = runtime.data ?? null;
  const runtimeJob = rt?.state === "installing" ? rt.job_id ?? trackedRuntimeJob : trackedRuntimeJob;
  const runtimeIds = runtimeJob ? [runtimeJob] : [];
  const runtimeEntries = useJobEntries(runtimeIds);
  const offerRuntime = !!rt && ML_RUNTIME_NEEDS_INSTALL.includes(rt.state) && !runtimeDismissed && !runtimeJob;
  const offerModels = !dismissed && recommended.length > 0;
  const reloadRuntime = runtime.reload;
  useJobEnds(runtimeIds, (_id, state) => {
    useMlRuntimeSession.getState().track(null);
    if (state !== "completed") {
      void reloadRuntime();
      notify("Local processing libraries could not be installed. Open Settings → Models to retry.", "error");
      return;
    }
    void restartWhenIdle(true);
  }, () => void reloadRuntime());
  /** Restart once the libraries wait for it and no other job runs; otherwise keep it pending. */
  async function restartWhenIdle(justInstalled: boolean) {
    const latest = await getMlRuntime(api).catch(() => null);
    void reloadRuntime();
    const session = useMlRuntimeSession.getState();
    if (latest === null) {
      // Engine briefly unreachable: keep any pending restart and let the next poll retry.
      if (justInstalled) session.setRestartPending(true);
      return;
    }
    if (latest.state !== "restart_required") { session.setRestartPending(false); return; }
    const restart = useConnectionStore.getState().restartEngine;
    if (!latest.other_jobs_active && restart) {
      session.setRestartPending(false);
      notify("Local processing libraries installed. Restarting the engine…");
      restart();
    } else {
      session.setRestartPending(true);
      if (justInstalled) notify("Local processing libraries installed. Restart the engine to finish once running jobs are done (Settings → Models).");
    }
  }
  const restartPending = useMlRuntimeSession((s) => s.restartPending);
  useEffect(() => {
    // other_jobs_active covers every job kind, not only the model installs tracked here.
    if (!restartPending) return;
    const timer = setInterval(() => { void restartWhenIdle(false); }, 15_000);
    return () => clearInterval(timer);
    // restartWhenIdle reads live state through getState(); only the pending flag owns the timer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restartPending]);
  const reloadHealth = readiness.reload;
  const reloadModels = res.reload;
  useEffect(() => {
    if (readiness.data?.probes_complete || readiness.error) return;
    const timer = setInterval(() => { void reloadHealth(); void reloadModels(); }, 1500);
    return () => clearInterval(timer);
  }, [readiness.data?.probes_complete, readiness.error, reloadHealth, reloadModels]);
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
    useModelInstallStore.getState().forget(id);
    if (useMlRuntimeSession.getState().restartPending) void restartWhenIdle(false);
    void res.reload();
    if (state === "failed") notify("A model could not be installed. Open Settings → Models to retry.", "error");
    if (state === "completed") notify("Model installed.");
  }, () => void reconcile());
  useEffect(() => {
    if (!active.length) return;
    const timer = setInterval(() => { void reconcile(); }, 5000);
    return () => clearInterval(timer);
    // Reconcile reads the latest tracked jobs; only the stable loader and active count own the timer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active.length, res.reloadAndGet]);
  const close = () => { setDismissed(true); localStorage.setItem(CONSENT_KEY, "seen"); };
  const later = () => { if (offerModels) close(); setRuntimeDismissed(true); };
  async function install() {
    setBusy(true);
    try {
      if (offerRuntime) {
        const r = await installMlRuntime(api);
        useMlRuntimeSession.getState().track(r.job_id ?? null);
        void runtime.reload();
      }
      if (!offerModels) { setRuntimeDismissed(true); notify("Installing local processing libraries. You can continue using the workspace."); return; }
      // A second window or a background install may have changed readiness while
      // consent was open. Never issue an install from that stale list.
      const latest = await listModels(api);
      const missing = recommended.filter((m) => latest.some((live) => live.model_id === m.model_id && live.status !== "installed" && !live.install_job_id));
      for (const m of missing) {
        if (/NC|non.?commercial/i.test(m.license)) localStorage.setItem(`frameflow.model-license:${m.model_id}:${m.version}`, "accepted");
        const r = await installModel(api, m.model_id);
        if (r.job_id) useModelInstallStore.getState().track(m.model_id, r.job_id);
      }
      close(); setRuntimeDismissed(true); await res.reload(); notify(missing.length ? "Model installation started. You can continue using the workspace." : "The required models are already installed.");
    } catch (e) { notify(toApiError(e).message, "error"); }
    finally { setBusy(false); }
  }
  const needsAck = recommended.some((m) => /NC|non.?commercial/i.test(m.license));
  return <>
    {(offerModels || offerRuntime) && readiness.data?.probes_complete && !res.loading && !providers.loading && !runtime.loading && !res.error && <div className="modal-backdrop"><section className="modal-panel" role="dialog" aria-modal="true" aria-labelledby="models-welcome-title">
      <h2 id="models-welcome-title">Prepare local processing</h2><p>Your installed models and providers have been checked. Only the missing items below will be downloaded.</p>
      {models.some((m) => m.status === "installed") && <p className="field-help">{models.filter((m) => m.status === "installed").length} models already installed — ready to use.</p>}
      {providers.data?.providers.filter((p) => p.capabilities.local && p.availability?.available).map((p) => <p key={p.provider_id} className="field-help">{p.provider_id}: ready on this computer.</p>)}
      <ul className="plain-list">
        {offerRuntime && rt && <li>Local processing libraries · {rt.download_bytes != null ? formatBytes(rt.download_bytes) : "size unknown"} · OCR, speech recognition, separation and F5 voice{rt.state === "damaged" ? " (reinstall: the installed copy is damaged)" : rt.state === "mismatch" ? " (update for this app version)" : ""}</li>}
        {offerModels && recommended.map((m) => <li key={m.model_id}>{m.model_id} · {formatBytes(m.size_bytes)} · {m.license}</li>)}
      </ul>
      {offerModels && needsAck && <label className="check-row"><input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />I accept the listed non-commercial model license restrictions.</label>}
      <p className="field-help">Local voice cloning also needs a reference audio clip in each video’s Setup. Translation through Ollama needs Ollama running with the selected model.</p>
      <div className="dialog-actions"><button className="button secondary" disabled={busy} onClick={later}>Later</button><button className="button primary" disabled={busy || (offerModels && needsAck && !ack)} onClick={() => void install()}>{busy ? "Starting installs…" : offerRuntime ? "Install" : "Install default models"}</button></div>
    </section></div>}
    {runtimeJob && <aside className="background-progress" aria-label="Library installation"><Link to="/settings?section=models">Installing local processing libraries</Link>
      <JobProgress label={runtimeEntries[runtimeJob]?.step ?? "Queued for installation"} progress={runtimeEntries[runtimeJob]?.state === "running" ? runtimeEntries[runtimeJob]?.progress : null} startedAt={runtimeEntries[runtimeJob]?.startedAt} />
    </aside>}
    {active.length > 0 && <aside className="background-progress" aria-label="Model installation"><Link to="/settings?section=models">Installing models ({active.length})</Link>
      <JobProgress label={entries[active[0]]?.step ?? "Queued for installation"} progress={entries[active[0]]?.state === "running" ? entries[active[0]]?.progress : null} startedAt={entries[active[0]]?.startedAt} />
    </aside>}
  </>;
}
