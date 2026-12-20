import { useId, useRef, useState, type FormEvent } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import { ApiError } from "@/lib/api/errors";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import {
  deleteAIConnection, listAIConnections, listAIModels, probeAIConnection, saveAIConnection, updateAICredential,
  type AICapability, type AIConnection, type AIConnectionInput, type AIModel, type AIProtocol,
} from "@/features/ai/ai-api";
import { Icon } from "@/lib/ui/Icon";
import "@/app/workspace-settings.css";

const GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta";
const GEMINI_COMPAT_URL = `${GEMINI_URL}/openai`;
const ANTHROPIC_URL = "https://api.anthropic.com/v1";
const INITIAL: AIConnectionInput = {
  label: "Gemini", provider: "gemini", protocol: "gemini_native", base_url: GEMINI_URL, model: "", timeout_s: 60,
};
const PROBE_LABEL: Record<AIConnection["probe_status"], string> = {
  untested: "Untested", ok: "Probe passed", auth_failed: "Authentication failed",
  rate_limited: "Rate limited", unreachable: "Endpoint unreachable", failed: "Probe failed",
};
const CAPABILITY_LABEL: Record<AICapability, string> = {
  text: "Text", tools: "Tool calls", image: "Image input", audio: "Audio input", video: "Video input", continuation: "Tool result continuation", usage: "Usage reporting",
};

function inputFrom(connection: AIConnection | null): AIConnectionInput {
  if (!connection) return { ...INITIAL };
  const { label, provider, protocol, base_url, model, timeout_s } = connection;
  return { label, provider, protocol, base_url, model, timeout_s };
}

function ConnectionCard({ connection, onSaved, onRemove }: {
  connection: AIConnection | null;
  onSaved(connection: AIConnection): void;
  onRemove(): void;
}) {
  const api = useApi();
  const id = useId();
  const keyInput = useRef<HTMLInputElement>(null);
  const initial = inputFrom(connection);
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [models, setModels] = useState<AIModel[] | null>(null);
  const [confirm, setConfirm] = useState<"key" | "connection" | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);

  const patch = (patch: Partial<AIConnectionInput>) => setDraft((current) => ({ ...current, ...patch }));
  const run = async (action: () => Promise<void>, credential = false) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      if (credential) {
        const { status, code } = toApiError(e);
        setError(new ApiError("The API key could not be updated. Refresh the connection and try again.", { status, code }));
      } else {
        setError(toApiError(e));
      }
    } finally {
      setBusy(false);
      setConfirm(null);
    }
  };
  const adopt = (saved: AIConnection) => {
    setDraft(inputFrom(saved));
    setModels(null);
    onSaved(saved);
  };
  function submit(e: FormEvent) {
    e.preventDefault();
    if (connection && !dirty) return;
    const body = { ...draft, label: draft.label.trim(), model: draft.model.trim(), base_url: draft.base_url.trim() };
    if (!body.model || !body.label || !body.base_url) return;
    void run(async () => adopt(await saveAIConnection(api, body, connection)));
  }

  return <div className={`provider-card${connection ? "" : " is-new"}`} role="group" aria-label={connection?.label ?? "New AI connection"}>
    <div className="provider-card-head">
      <div className="provider-title">
        <strong>{connection?.label ?? "New AI connection"}</strong>
        {connection && <>
          <span className="chip">{PROBE_LABEL[connection.probe_status]}</span>
          <span className={`chip ${connection.key_present ? "chip-ok" : "chip-warn"}`}>{connection.key_present ? "Key saved" : "No key"}</span>
        </>}
      </div>
      <button type="button" className="button secondary small provider-remove-button" disabled={busy} onClick={() => connection ? setConfirm("connection") : onRemove()}>
        <Icon name="close" size={14} />{connection ? "Remove connection" : "Discard"}
      </button>
    </div>
    <form onSubmit={submit}>
      <div className="field-grid">
        <label className="field"><span className="form-label">Connection name</span>
          <input className="form-input" required maxLength={120} value={draft.label} disabled={busy} onChange={(e) => patch({ label: e.target.value })} />
        </label>
        <label className="field"><span className="form-label">Protocol</span>
          <select className="form-input" value={draft.protocol} disabled={busy} onChange={(e) => {
            const protocol = e.target.value as AIProtocol;
            const standardUrl = [GEMINI_URL, GEMINI_COMPAT_URL].includes(draft.base_url);
            patch({ protocol, base_url: standardUrl ? (protocol === "gemini_native" ? GEMINI_URL : protocol === "openai_chat_completions" ? GEMINI_COMPAT_URL : ANTHROPIC_URL) : draft.base_url });
            setModels(null);
          }}>
            <option value="gemini_native">Gemini native</option>
            <option value="openai_chat_completions">OpenAI-compatible Chat Completions</option>
            <option value="anthropic_messages">Anthropic Messages (x-api-key)</option>
          </select>
        </label>
        <div className="field"><label className="form-label" htmlFor={`${id}-url`}>Base URL</label>
          <input id={`${id}-url`} className="form-input mono" type="url" required maxLength={2048} spellCheck={false} value={draft.base_url} disabled={busy}
            aria-describedby={`${id}-url-help`} onChange={(e) => { patch({ base_url: e.target.value }); setModels(null); }} />
          <span className="field-help" id={`${id}-url-help`}>Include the API version or gateway prefix. Enter the key separately.</span>
        </div>
        <label className="field"><span className="form-label">Model ID</span>
          <input className="form-input mono" required maxLength={200} spellCheck={false} value={draft.model} disabled={busy} onChange={(e) => patch({ model: e.target.value })} />
        </label>
        <label className="field"><span className="form-label">Timeout (seconds)</span>
          <input className="form-input" type="number" min={1} max={300} step="any" required value={draft.timeout_s || ""} disabled={busy}
            onChange={(e) => patch({ timeout_s: Number(e.target.value) })} />
        </label>
        {models && models.length > 0 && <label className="field"><span className="form-label">Discovered models</span>
          <select className="form-input" value="" disabled={busy} onChange={(e) => patch({ model: e.target.value })}>
            <option value="" disabled>Choose a model</option>
            {models.map((model) => <option key={model.id} value={model.id}>{model.label} ({model.id})</option>)}
          </select>
        </label>}
      </div>
      {connection?.key_present && (draft.base_url !== initial.base_url || draft.protocol !== initial.protocol) &&
        <p className="field-help">If you change the endpoint or protocol, enter the API key again after saving.</p>}
      <div className="section-actions">
        <button type="submit" className="button primary small" disabled={busy || (!!connection && !dirty)}>{connection ? "Save connection" : "Create connection"}</button>
        {dirty && connection && <button type="button" className="button secondary small" disabled={busy} onClick={() => {
          setDraft(initial); setModels(null); setError(null);
        }}>Discard changes</button>}
      </div>
      {connection?.probe_detail && <p className="field-error ai-probe-detail" role="alert">{connection.probe_detail}</p>}
    </form>
    {connection && <>
      <form className="key-form" onSubmit={(e) => {
        e.preventDefault();
        const input = keyInput.current;
        if (!input || !input.value || dirty || busy) return;
        const key = input.value;
        input.value = "";
        void run(async () => adopt(await updateAICredential(api, connection, key)), true);
      }}>
        <div className="field">
          <label className="form-label" htmlFor={`${id}-key`}>API key</label>
          <div className="inline-controls">
            <input ref={keyInput} id={`${id}-key`} className="form-input" type="password" autoComplete="off" required spellCheck={false}
              disabled={dirty || busy} placeholder={connection.key_present ? "Enter a new key to replace the stored one" : "Paste the API key"} />
            <button type="submit" className="button primary small" disabled={dirty || busy}>Save key</button>
            {connection.key_present && <button type="button" className="button secondary small" disabled={dirty || busy} onClick={() => setConfirm("key")}>Delete key</button>}
          </div>
          <p className="field-help">Stored in the system keychain.</p>
        </div>
      </form>
      <div className="section-actions">
        <button type="button" className="button secondary small" disabled={dirty || busy} onClick={() =>
          void run(async () => adopt(await probeAIConnection(api, connection.id)))
        }>Check connection</button>
        <button type="button" className="button secondary small" disabled={dirty || busy} onClick={() =>
          void run(async () => setModels((await listAIModels(api, connection.id)).models))
        }>List models</button>
        {busy && <span role="status">Working…</span>}
      </div>
      <p className="field-help">Checking the connection sends up to six small test requests to the configured endpoint.</p>
      {models?.length === 0 && <p role="status">The endpoint returned no models. You can enter a model ID manually.</p>}
      <ul className="provider-meta" aria-label="Model capabilities">
        {(Object.entries(CAPABILITY_LABEL) as [AICapability, string][]).map(([capability, label]) => {
          const supported = connection.capabilities[capability];
          return <li key={capability}>{label} · {supported === true ? "Supported" : supported === false ? "Unavailable" : "Unverified"}</li>;
        })}
      </ul>
    </>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {connection && confirm && <ConfirmDialog
      title={confirm === "key" ? "Delete API key" : "Remove AI connection"}
      message={confirm === "key" ? `Delete the stored API key for ${connection.label}?` : `Remove ${connection.label} and its stored API key?`}
      confirmLabel={confirm === "key" ? "Delete key" : "Remove connection"} pending={busy}
      onCancel={() => setConfirm(null)} onConfirm={() => {
        if (confirm === "key") void run(async () => adopt(await updateAICredential(api, connection, null)), true);
        else void run(async () => { await deleteAIConnection(api, connection); onRemove(); });
      }}
    />}
  </div>;
}

export function AIConnectionsSection() {
  const api = useApi();
  const generation = useGeneration();
  const connections = useResource(() => listAIConnections(api), [api, generation]);
  const [adding, setAdding] = useState(false);
  const adopt = (saved: AIConnection) => connections.setData((previous) => {
    const current = previous?.connections ?? [];
    if (current.some((c) => c.id === saved.id)) return { connections: current.map((c) => c.id === saved.id ? saved : c) };
    return { connections: [...current, saved] };
  });
  return <section className="settings-section" id="settings-ai-connections" aria-labelledby="settings-ai-connections-title">
    <div className="settings-section-head"><div>
      <h2 id="settings-ai-connections-title">AI Connections</h2>
      <p className="muted">Configure Gemini for the AI Workflow tab in the editor. Select the protocol your endpoint supports.</p>
    </div></div>
    <ErrorBanner error={connections.error} onRetry={() => void connections.reload()} />
    {connections.loading && <p role="status">Loading AI connections…</p>}
    {connections.data && <div className="provider-list">
      {connections.data.connections.map((connection) => <ConnectionCard key={`${generation}:${connection.id}:${connection.revision}`}
        connection={connection} onSaved={adopt} onRemove={() => connections.setData((previous) => ({
          connections: (previous?.connections ?? []).filter((c) => c.id !== connection.id),
        }))} />)}
      {adding && <ConnectionCard key={generation} connection={null} onSaved={(saved) => { adopt(saved); setAdding(false); }} onRemove={() => setAdding(false)} />}
      {!adding && <div className="section-actions"><button type="button" className="button secondary" onClick={() => setAdding(true)}>Add Gemini connection</button></div>}
    </div>}
  </section>;
}
