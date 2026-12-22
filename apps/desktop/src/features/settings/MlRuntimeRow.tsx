import { useState } from "react";
import { RestartEngineButton } from "@/app/SidecarGate";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { MlRuntimeView } from "@/lib/api/types";
import { formatBytes } from "@/lib/format";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { JobProgress } from "@/lib/ui/JobProgress";
import { toApiError, useResource } from "@/lib/use-resource";
import { getMlRuntime, installMlRuntime, verifyMlRuntime } from "./api";
import { useJobEnds, useJobEntries } from "./job-progress";
import { useMlRuntimeSession } from "./ml-runtime-store";

const STATUS: Record<MlRuntimeView["state"], string> = {
  not_needed: "Included with this app",
  missing: "Not installed",
  installing: "Installing",
  restart_required: "Installed · restart the engine to finish",
  installed: "Installed",
  mismatch: "Installed for another app version",
  damaged: "Damaged",
};

/** OCR, speech recognition, separation and F5 voice libraries, downloaded once after consent. Hidden when the build bundles them. */
export function MlRuntimeRow() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => getMlRuntime(api), [api, generation]);
  const tracked = useMlRuntimeSession((s) => s.jobId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [verified, setVerified] = useState<string | null>(null);
  const view = res.data;
  const jobId = view?.job_id ?? tracked;
  const ids = jobId ? [jobId] : [];
  const entries = useJobEntries(ids);
  useJobEnds(ids, () => { useMlRuntimeSession.getState().track(null); void res.reload(); }, () => void res.reload());
  if (!view || view.state === "not_needed") return null;
  const installing = view.state === "installing";
  const entry = jobId ? entries[jobId] : undefined;
  async function install() {
    setBusy(true); setError(null);
    try { const next = await installMlRuntime(api); useMlRuntimeSession.getState().track(next.job_id ?? null); await res.reload(); }
    catch (e) { setError(toApiError(e)); }
    finally { setBusy(false); }
  }
  async function verify() {
    setBusy(true); setError(null); setVerified(null);
    try {
      const r = await verifyMlRuntime(api);
      setVerified(r.ok ? `All ${r.checked_files} files match.` : `Problem found: ${r.detail ?? "unknown"}`);
      await res.reload();
    } catch (e) { setError(toApiError(e)); }
    finally { setBusy(false); }
  }
  return <div role="group" aria-label="Local processing libraries" className="model-row">
    <div className="model-main">
      <div className="model-title"><strong>Local processing libraries</strong></div>
      <div className="model-meta"><span>OCR · speech recognition · separation · F5 voice</span>{view.download_bytes != null && <span>{formatBytes(view.download_bytes)} download</span>}</div>
      {installing && <JobProgress label="Local processing libraries install progress" progress={entry?.state === "running" ? entry.progress : null} startedAt={entry?.startedAt} />}
      {installing && entry?.step && <span className="field-help">{entry.step}</span>}
      {view.detail && !installing && <span className="field-help">{view.detail}</span>}
      {verified && <span className="field-help">{verified}</span>}
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
    </div>
    <div className="model-status">
      <span className={`chip${view.state === "installed" ? " chip-ok" : view.state === "damaged" ? " chip-bad" : ""}`}>{STATUS[view.state]}</span>
      {(view.state === "missing" || view.state === "mismatch") && <button type="button" className="button primary small" disabled={busy} onClick={() => void install()}>Install</button>}
      {view.state === "damaged" && <button type="button" className="button secondary small" disabled={busy} onClick={() => void install()}>Reinstall</button>}
      {view.state === "restart_required" && <RestartEngineButton className="button primary small" />}
      {(view.state === "installed" || view.state === "damaged") && <button type="button" className="button secondary small" disabled={busy} onClick={() => void verify()}>Verify files</button>}
    </div>
  </div>;
}
