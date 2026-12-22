import { useEffect, useState } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { ModelState } from "@/lib/api/types";
import { formatBytes, formatUtc } from "@/lib/format";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { jobStateLabel } from "@/features/jobs/states";
import type { JobEntry } from "@/features/jobs/sync-store";
import { installModel, listModels } from "./api";
import { useJobEnds, useJobEntries } from "./job-progress";
import { useModelInstallStore } from "./model-install-store";
import { JobProgress } from "@/lib/ui/JobProgress";
import { MlRuntimeRow } from "./MlRuntimeRow";

const AREAS: { area: ModelState["area"]; label: string; title: string }[] = [
  { area: "tts", label: "TTS", title: "Voice synthesis (TTS)" },
  { area: "ocr", label: "OCR", title: "Text recognition (OCR)" },
  { area: "asr", label: "ASR", title: "Speech recognition (ASR)" },
  { area: "separation", label: "Separation", title: "Voice / music separation" },
];

function ModelRow({ model, jobId, entry, failed, busy, onInstall }: {
  model: ModelState; jobId: string | null; entry: JobEntry | undefined; failed: boolean; busy: boolean; onInstall(): void;
}) {
  const installing = jobId !== null;
  const nonCommercial = model.area === "tts" && /NC|non.?commercial/i.test(model.license);
  const licenseKey = `frameflow.model-license:${model.model_id}:${model.version}`;
  const [acknowledged, setAcknowledged] = useState(() => localStorage.getItem(licenseKey) === "accepted");
  return <div role="group" aria-label={`Model ${model.model_id}`} className="model-row">
    <div className="model-main">
      <div className="model-title"><strong className="mono">{model.model_id}</strong>{model.default && <span className="chip">Default</span>}</div>
      <div className="model-meta"><span>{model.backend}</span><span>v{model.version}</span><span>{formatBytes(model.size_bytes)}</span><span>{model.license}</span></div>
      {installing && <JobProgress label={`${model.model_id} install progress`} progress={entry?.state === "running" ? entry.progress : null} startedAt={entry?.startedAt} />}
      {installing && <span className="field-help">Installing · {jobStateLabel(entry?.state ?? "queued")}{entry?.step ? ` · ${entry.step}` : ""}</span>}
      {nonCommercial && <label className="check-row"><input type="checkbox" checked={acknowledged} onChange={(e) => { setAcknowledged(e.target.checked); localStorage.setItem(licenseKey, e.target.checked ? "accepted" : ""); }} />I acknowledge this model is for non-commercial use only ({model.license}).</label>}
      {failed && !installing && <p className="field-error">Install failed</p>}
    </div>
    <div className="model-status">
      {model.status === "installed" && !installing && <><span className="chip chip-ok">Installed</span>{model.installed_at && <span className="muted small">{formatUtc(model.installed_at)}</span>}</>}
      {model.status === "corrupt" && !installing && <span className="chip chip-bad">Damaged</span>}
      {model.status === "not_installed" && !installing && <span className="chip">Not installed</span>}
      {model.status === "not_installed" && !installing && <button type="button" className="button primary small" disabled={busy || (nonCommercial && !acknowledged)} onClick={onInstall}>Install</button>}
      {model.status === "corrupt" && !installing && <button type="button" className="button secondary small" disabled={busy || (nonCommercial && !acknowledged)} onClick={onInstall}>Reinstall</button>}
    </div>
  </div>;
}

/** Local models by area. Installs are explicit; progress comes from job events and the list is refetched when a job ends. */
export function ModelsSection() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listModels(api), [api, generation]);
  const [started, setStarted] = useState<Record<string, string>>({});
  const [ended, setEnded] = useState<ReadonlySet<string>>(new Set());
  const [failedModels, setFailedModels] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const models = res.data ?? [];
  const globallyStarted = useModelInstallStore((s) => s.jobs);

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
  return <section className="settings-section" id="settings-models" aria-labelledby="settings-models-title">
    <h2 id="settings-models-title">Models</h2>
    <p className="muted">Recognition, separation and voice models run on this computer. FrameFlow never downloads a model until you install it here.</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    <MlRuntimeRow />
    {res.data && models.length === 0 && <p className="muted">No models are available for this computer.</p>}
    {AREAS.map(({ area, label, title }) => {
      const group = models.filter((m) => m.area === area);
      if (group.length === 0) return null;
      return <div key={area} role="group" aria-label={`${label} models`} className="model-group">
        <h3 className="subheading">{title}</h3>
        {group.map((m) => {
          const jobId = jobFor(m);
          return <ModelRow key={`${m.model_id}:${m.version}`} model={m} jobId={jobId} entry={jobId ? entries[jobId] : undefined} failed={failedModels.has(m.model_id)}
            busy={busy !== null} onInstall={() => void install(m.model_id)} />;
        })}
      </div>;
    })}
  </section>;
}
