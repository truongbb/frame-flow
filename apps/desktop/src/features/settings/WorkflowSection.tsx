import { useId, useState, type FormEvent } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import { ApiError } from "@/lib/api/errors";
import type { WorkflowMode, WorkflowSettings } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { listAIConnections, type AIConnection } from "@/features/ai/ai-api";
import { getWorkflowSettings, putWorkflowSettings } from "./api";
import { WORKFLOW_MODES } from "./workflow-modes";
import "@/app/workspace-settings.css";

const inRange = (text: string, min: number, max: number) => /^\d+$/.test(text) && Number(text) >= min && Number(text) <= max;

function WorkflowForm({ saved, connections, onSaved }: { saved: WorkflowSettings; connections: AIConnection[]; onSaved(next: WorkflowSettings): void }) {
  const api = useApi();
  const id = useId();
  const [mode, setMode] = useState<WorkflowMode>(saved.default_mode);
  const savedConnectionId = connections.some((c) => c.id === saved.ai_connection_id) ? (saved.ai_connection_id ?? "") : "";
  const [connectionId, setConnectionId] = useState(savedConnectionId);
  const [turns, setTurns] = useState(String(saved.max_turns));
  const [repairs, setRepairs] = useState(String(saved.max_repairs));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const isAI = mode !== "manual";
  const body: WorkflowSettings = {
    default_mode: mode, ai_connection_id: connectionId || null, max_turns: Number(turns), max_repairs: Number(repairs),
  };
  const valid = inRange(turns, 1, 200) && inRange(repairs, 0, 10) && (!isAI || connectionId !== "");
  const dirty = JSON.stringify(body) !== JSON.stringify({ ...saved, ai_connection_id: savedConnectionId || null });

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy || !valid || !dirty) return;
    setBusy(true);
    setError(null);
    try {
      onSaved(await putWorkflowSettings(api, body));
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setBusy(false);
    }
  }

  return <form className="workflow-form" onSubmit={submit}>
    <div className="mode-options" role="radiogroup" aria-labelledby={`${id}-mode`}>
      <span className="form-label" id={`${id}-mode`}>Chế độ mặc định</span>
      {WORKFLOW_MODES.map((option) => <div key={option.value} className="mode-option">
        <label><input type="radio" name={`${id}-mode`} value={option.value} checked={mode === option.value} disabled={busy}
          aria-describedby={`${id}-${option.value}-help`} onChange={() => setMode(option.value)} /> {option.label}</label>
        <span className="field-help" id={`${id}-${option.value}-help`}>{option.help}</span>
      </div>)}
    </div>
    {/* Each field is label → input → optional help, top-aligned, so help text never shifts its neighbours. */}
    <div className="field-grid workflow-limits">
      <div className="field"><label className="form-label" htmlFor={`${id}-connection`}>AI connection</label>
        <select id={`${id}-connection`} className="form-input" value={connectionId} required={isAI} disabled={busy}
          aria-describedby={isAI && !connectionId ? `${id}-connection-help` : undefined} onChange={(e) => setConnectionId(e.target.value)}>
          <option value="">{isAI ? "Choose a connection" : "None"}</option>
          {connections.map((c) => <option key={c.id} value={c.id}>{c.label} · {c.model}</option>)}
        </select>
        {isAI && !connectionId && <span className="field-help" id={`${id}-connection-help`}>Bắt buộc với chế độ AI.</span>}
      </div>
      <div className="field"><label className="form-label" htmlFor={`${id}-turns`}>Lượt tối đa</label>
        <input id={`${id}-turns`} className="form-input" type="number" min={1} max={200} step={1} value={turns} disabled={busy} onChange={(e) => setTurns(e.target.value)} />
      </div>
      <div className="field"><label className="form-label" htmlFor={`${id}-repairs`}>Repair tối đa</label>
        <input id={`${id}-repairs`} className="form-input" type="number" min={0} max={10} step={1} value={repairs} disabled={busy} onChange={(e) => setRepairs(e.target.value)} />
      </div>
    </div>
    <div className="section-actions">
      <button type="submit" className="button primary small" disabled={busy || !valid || !dirty}>Save workflow</button>
      {busy && <span role="status">Saving…</span>}
    </div>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
  </form>;
}

export function WorkflowSection() {
  const api = useApi();
  const generation = useGeneration();
  const settings = useResource(() => getWorkflowSettings(api), [api, generation]);
  const connections = useResource(() => listAIConnections(api), [api, generation]);
  const error = settings.error ?? connections.error;
  return <section className="settings-section" id="settings-workflow" aria-labelledby="settings-workflow-title">
    <div className="settings-section-head"><div>
      <h2 id="settings-workflow-title">Workflow</h2>
      <p className="muted">Chế độ mặc định cho video mới và giới hạn mỗi lần chạy AI.</p>
    </div></div>
    <ErrorBanner error={error} onRetry={() => { void settings.reload(); void connections.reload(); }} />
    {(settings.loading || connections.loading) && !error && <p role="status">Loading workflow settings…</p>}
    {settings.data && connections.data && <WorkflowForm key={`${generation}:${JSON.stringify(settings.data)}`}
      saved={settings.data} connections={connections.data.connections} onSaved={settings.setData} />}
  </section>;
}
