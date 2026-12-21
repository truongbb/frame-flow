import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { ProviderSettingsResponse } from "@/lib/api/types";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { deleteProviderKey, getProviderSettings, putProviderKey, putProviderSettings } from "./api";
import { emptyProviderRow, rowsFromResponse, serverRowErrors, toProviderSettingsPut, validateProviderRows, type ProviderRow } from "./provider-form";
import { Link } from "react-router";
import { notify } from "@/lib/ui/notifications";
import "@/app/workspace-settings.css";

/** The API has no currency field: amounts are shown in the literal "configured monetary unit". */
const MONEY = "configured monetary unit";
const ROLE_LABEL: Record<ProviderRow["role"], string> = { translation: "Translation", tts: "Voice (TTS)" };

function optionHelp(adapter: string, option: string): { help?: string; placeholder?: string } {
  if (option === "speed" && (adapter === "f5_local" || adapter === "vizip_local")) return { help: "Vietnamese voice pace. Leave blank for 0.65, recommended for clear speech. Higher values speak faster.", placeholder: "0.65 — Vietnamese default" };
  if (option === "speed") return { help: "Voice speed multiplier. Leave blank for 1 (normal); 0.9 is slower and 1.1 is faster.", placeholder: "1 — normal speed" };
  if (option === "base_url" && adapter === "ollama_local") return { help: "Address of Ollama running on this computer. Leave blank to use http://127.0.0.1:11434.", placeholder: "http://127.0.0.1:11434" };
  if (option === "base_url") return { help: "Provider API address. Leave blank to use the adapter default.", placeholder: "Adapter default" };
  return {};
}

function formatAmount(n: number): string { return n.toLocaleString("en", { maximumFractionDigits: 6 }); }

function LabeledField({ label, help, errors, children }: { label: string; help?: string; errors: string[]; children(id: string, describedBy: string | undefined): ReactNode }) {
  const id = useId();
  const errId = `${id}-err`;
  const helpId = `${id}-help`;
  return <div className="field">
    <label className="form-label" htmlFor={id}>{label}</label>
    {children(id, errors.length > 0 ? errId : help ? helpId : undefined)}
    {help && errors.length === 0 && <p className="field-help" id={helpId}>{help}</p>}
    {errors.length > 0 && <div id={errId}>{errors.map((m) => <p key={m} className="field-error">{m}</p>)}</div>}
  </div>;
}

/** Write-only key form. The typed key lives only in this input and is cleared as soon as it is submitted. */
function ProviderKeyForm({ providerId, keyPresent, disabled, onKeyState }: { providerId: string; keyPresent: boolean; disabled: boolean; onKeyState(present: boolean): void }) {
  const api = useApi();
  const id = useId();
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  async function save(e: FormEvent) {
    e.preventDefault();
    const value = draft;
    setDraft("");
    if (value === "" || busy || disabled) return;
    setBusy(true); setError(null);
    try { onKeyState((await putProviderKey(api, providerId, value)).key_present); }
    catch (err) { setError(toApiError(err)); }
    finally { setBusy(false); }
  }
  async function remove() {
    setBusy(true); setError(null);
    try { onKeyState((await deleteProviderKey(api, providerId)).key_present); setConfirm(false); }
    catch (err) { setConfirm(false); setError(toApiError(err)); }
    finally { setBusy(false); }
  }
  return <form className="key-form" onSubmit={(e) => void save(e)}>
    <div className="field">
      <label className="form-label" htmlFor={id}>API key for {providerId}</label>
      <div className="inline-controls">
        <input id={id} className="form-input" type="password" autoComplete="off" spellCheck={false} value={draft} disabled={busy || disabled}
          placeholder={keyPresent ? "Enter a new key to replace the stored one" : "Paste the provider key"} onChange={(e) => setDraft(e.target.value)} />
        <button type="submit" className="button primary small" disabled={busy || disabled || draft === ""}>Save key</button>
        {keyPresent && <button type="button" className="button secondary small" disabled={busy || disabled} onClick={() => setConfirm(true)}>Delete key</button>}
      </div>
      <p className="field-help">Stored in the system keychain. FrameFlow never shows a saved key again.</p>
    </div>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {confirm && <ConfirmDialog title="Delete key" message={`Delete the stored key for ${providerId}?`} confirmLabel="Delete key" pending={busy}
      onCancel={() => setConfirm(false)} onConfirm={() => void remove()} />}
  </form>;
}

interface FormState { rows: ProviderRow[]; keys: string[] }

/** Providers: model, options, price and daily cap per provider (full-replacement save), plus write-only keys. */
export function ProvidersSection() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => getProviderSettings(api), [api, generation]);
  const nextKey = useRef(0);
  const [adopted, setAdopted] = useState<ProviderSettingsResponse | undefined>(undefined);
  const [form, setForm] = useState<FormState>({ rows: [], keys: [] });
  const [touched, setTouched] = useState<ReadonlySet<string>>(new Set());
  const [serverErrors, setServerErrors] = useState<Record<string, string[]>>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);

  // Adopt every loaded or saved response as the new baseline (rows keyed by their saved provider id).
  if (res.data && res.data !== adopted) {
    setAdopted(res.data);
    const rows = rowsFromResponse(res.data);
    setForm({ rows, keys: rows.map((r) => `saved:${r.provider_id}`) });
    setTouched(new Set());
    setServerErrors({});
  }

  const local = validateProviderRows(form.rows);
  const invalid = Object.keys(local).length > 0;
  const dirty = adopted !== undefined && JSON.stringify(toProviderSettingsPut(form.rows)) !== JSON.stringify(toProviderSettingsPut(rowsFromResponse(adopted)));

  function edit(i: number, patch: Partial<ProviderRow>, field: string) {
    setForm((f) => ({ ...f, rows: f.rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) }));
    setTouched((t) => new Set(t).add(`${form.keys[i]}.${field}`));
    setServerErrors({});
    setSaved(false);
  }
  function errorsFor(i: number, field: string, value: string): string[] {
    const path = `providers.${i}.${field}`;
    const shown = local[path] && (value.trim() !== "" || touched.has(`${form.keys[i]}.${field}`)) ? [local[path]] : [];
    const server = Object.entries(serverErrors).filter(([k]) => k === path || k.startsWith(`${path}.`)).flatMap(([, v]) => v);
    return [...shown, ...server];
  }
  function addRow() {
    setForm((f) => ({ rows: [...f.rows, emptyProviderRow()], keys: [...f.keys, `new:${nextKey.current++}`] }));
    setSaved(false);
  }
  function removeRow(key: string) {
    setForm((f) => { const i = f.keys.indexOf(key); return i < 0 ? f : { rows: f.rows.filter((_, j) => j !== i), keys: f.keys.filter((_, j) => j !== i) }; });
    setServerErrors({});
    setConfirmRemove(null);
    setSaved(false);
  }
  function setKeyPresent(providerId: string, present: boolean) {
    setForm((f) => ({ ...f, rows: f.rows.map((r) => (r.view?.provider_id === providerId ? { ...r, view: { ...r.view, key_present: present } } : r)) }));
  }
  async function save() {
    if (invalid || saving) return;
    setSaving(true); setError(null); setSaved(false);
    try {
      res.setData(await putProviderSettings(api, toProviderSettingsPut(form.rows)));
      setSaved(true);
      notify("Provider settings saved.");
    } catch (e) {
      const err = toApiError(e);
      if (isApiError(err, "VALIDATION_FAILED")) setServerErrors(serverRowErrors(err.fieldErrors));
      setError(err);
    } finally { setSaving(false); }
  }

  const removing = confirmRemove ? form.rows[form.keys.indexOf(confirmRemove)] : null;
  return <section className="settings-section" id="settings-providers" aria-labelledby="settings-providers-title">
    <div className="settings-section-head">
      <div><h2 id="settings-providers-title">Providers</h2>
        <p className="muted">Translation and voice providers. Presets choose which provider, model and voice a video uses. Paid provider requests need a daily cap. Local providers run without keys or billing.</p></div>
      {dirty && <span className="status-pill">Unsaved changes</span>}
    </div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {res.loading && !adopted && <p className="muted">Loading providers…</p>}
    {adopted && form.rows.length === 0 && <p className="muted">No providers yet. Add one to translate or voice videos.</p>}
    <div className="provider-list">
      {form.rows.map((row, i) => {
        const key = form.keys[i];
        const view = row.view;
        const caps = view?.capabilities ?? res.data?.adapters?.[row.adapter.trim()] ?? null;
        const isLocal = caps?.local === true;
        const needsKey = !isLocal && caps?.requires_key !== false;
        const unit = view?.billing_unit ?? caps?.billing_unit ?? null;
        const name = view ? `Provider ${view.provider_id}` : `New provider ${i + 1}`;
        return <div key={key} role="group" aria-label={name} className={`provider-card${view ? "" : " is-new"}`}>
          <div className="provider-card-head">
            <div className="provider-title">
              <strong>{view ? view.provider_id : "New provider"}</strong>
              {view && <><span className="chip">{ROLE_LABEL[view.role]}</span><span className="chip mono">{view.adapter}</span>
                {needsKey && <span className={`chip ${view.key_present ? "chip-ok" : "chip-warn"}`}>{view.key_present ? "Key saved" : "No key"}</span>}</>}
            </div>
            <button type="button" className="provider-remove-button" disabled={saving} onClick={() => (view ? setConfirmRemove(key) : removeRow(key))}>Remove provider</button>
          </div>
          {!view && <div className="field-grid">
            <LabeledField label="Provider ID" help="Lowercase letters, digits, - or _" errors={errorsFor(i, "provider_id", row.provider_id)}>
              {(id, d) => <input disabled={saving} id={id} className="form-input" value={row.provider_id} aria-invalid={d ? true : undefined} aria-describedby={d} onChange={(e) => edit(i, { provider_id: e.target.value }, "provider_id")} />}
            </LabeledField>
            <LabeledField label="Role" errors={errorsFor(i, "role", row.role)}>
              {(id, d) => <select disabled={saving} id={id} className="form-input" value={row.role} aria-describedby={d} onChange={(e) => edit(i, { role: e.target.value as ProviderRow["role"] }, "role")}>
                <option value="translation">Translation</option><option value="tts">Voice (TTS)</option></select>}
            </LabeledField>
            <LabeledField label="Adapter" help="The adapter name; the engine checks it when you save" errors={errorsFor(i, "adapter", row.adapter)}>
              {(id, d) => <input disabled={saving} id={id} className="form-input mono" value={row.adapter} aria-invalid={d ? true : undefined} aria-describedby={d} onChange={(e) => edit(i, { adapter: e.target.value, options: {} }, "adapter")} />}
            </LabeledField>
          </div>}
          <div className="field-grid">
            <LabeledField label="Model" errors={errorsFor(i, "model", row.model)}>
              {(id, d) => <input disabled={saving} id={id} className="form-input" value={row.model} placeholder={caps?.default_model ?? "Adapter default"} aria-describedby={d} onChange={(e) => edit(i, { model: e.target.value }, "model")} />}
            </LabeledField>
            {(caps?.option_keys ?? []).map((opt) => <LabeledField key={opt} label={opt} help={optionHelp(row.adapter, opt).help} errors={errorsFor(i, `options.${opt}`, row.options[opt] ?? "")}>
              {(id, d) => <input disabled={saving} id={id} className="form-input" placeholder={optionHelp(row.adapter, opt).placeholder} inputMode={opt === "speed" ? "decimal" : undefined} value={row.options[opt] ?? ""} aria-describedby={d} onChange={(e) => edit(i, { options: { ...row.options, [opt]: e.target.value } }, `options.${opt}`)} />}
            </LabeledField>)}
            {!isLocal && <><LabeledField label={unit ? `Price per ${unit}` : "Price per billing unit"} help={`In the ${MONEY}`} errors={errorsFor(i, "unit_price", row.unit_price)}>
              {(id, d) => <input disabled={saving} id={id} className="form-input" inputMode="decimal" value={row.unit_price} aria-invalid={d ? true : undefined} aria-describedby={d} onChange={(e) => edit(i, { unit_price: e.target.value }, "unit_price")} />}
            </LabeledField>
            <LabeledField label={`Daily cap (${MONEY})`} errors={errorsFor(i, "daily_cap", row.daily_cap)}>
              {(id, d) => <input disabled={saving} id={id} className="form-input" inputMode="decimal" value={row.daily_cap} aria-invalid={d ? true : undefined} aria-describedby={d} onChange={(e) => edit(i, { daily_cap: e.target.value }, "daily_cap")} />}
            </LabeledField>
          </>}
          </div>
          {isLocal && <div className="provider-meta"><span className="chip">Local · no billing</span><p>{view?.availability?.available ? "Available" : view?.availability?.detail ?? "Readiness not checked"}</p>
            {!view?.availability?.available && row.adapter === "ollama_local" && <p>Start Ollama, then pull the selected model: <code>ollama pull {row.model && row.model !== "default" ? row.model : caps?.default_model ?? "qwen3:8b"}</code></p>}
            {!view?.availability?.available && row.adapter === "f5_local" && <Link className="text-link" to="/settings?section=models">Install the F5 voice model in Models</Link>}
            {!view?.availability?.available && row.adapter === "vizip_local" && <Link className="text-link" to="/settings?section=models">Install the ViZipVoice model in Models</Link>}
            {!view?.availability?.available && row.adapter === "vieneu_local" && <Link className="text-link" to="/settings?section=models">Install the VieNeu-TTS model in Models</Link>}
          </div>}
          {!isLocal && <div className="provider-meta">
            {view && <span>Reserved/used today: {formatAmount(view.usage_today)} ({MONEY})</span>}
            {row.daily_cap.trim() === "" && <p className="warn-text" role="note">No daily cap: requests to this provider are refused until you set one.</p>}
          </div>}
          {view && needsKey && <ProviderKeyForm providerId={view.provider_id} keyPresent={view.key_present} disabled={saving} onKeyState={(p) => setKeyPresent(view.provider_id, p)} />}
        </div>;
      })}
    </div>
    {adopted && <>
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <div className="section-actions">
        <button type="button" className="button secondary" disabled={saving} onClick={addRow}>Add provider</button>
        <span className="spacer" />
        {invalid && <span className="field-error">Fix the highlighted fields to save</span>}
        {saved && !dirty && <span className="ok-text">Saved</span>}
        <button type="button" className="button primary" disabled={invalid || saving} onClick={() => void save()}>{saving ? "Saving…" : "Save provider settings"}</button>
      </div>
    </>}
    {confirmRemove && removing && <ConfirmDialog title="Remove provider" message={`Remove ${removing.provider_id}? Its stored key is deleted too. The change applies when you save provider settings.`} confirmLabel="Remove"
      onCancel={() => setConfirmRemove(null)} onConfirm={() => removeRow(confirmRemove)} />}
  </section>;
}
