import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useLocale, useT, type Locale, type MessageKey, type T } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { ProviderSettingsResponse } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { deleteProviderKey, getProviderSettings, putProviderKey, putProviderSettings } from "./api";
import { emptyProviderRow, rowsFromResponse, serverRowErrors, toProviderSettingsPut, validateProviderRows, type ProviderRow } from "./provider-form";

/** The API has no currency field: amounts are shown in the literal "configured monetary unit" (`settings.providers.money`). */
const ROLE_LABEL: Record<ProviderRow["role"], MessageKey> = { translation: "settings.providers.roles.translation", tts: "settings.providers.roles.tts" };
const OLLAMA_DEFAULT_URL = "http://127.0.0.1:11434";
/** A shell command, not UI copy: it stays the same in every language. */
const ollamaPullCommand = (model: string) => `ollama pull ${model}`;
const LINK = "text-base text-accent-strong underline-offset-4 hover:underline";

function optionHelp(t: T, adapter: string, option: string): { help?: string; placeholder?: string } {
  if (option === "speed" && (adapter === "f5_local" || adapter === "vizip_local")) return { help: t("settings.providers.options.localSpeedHelp"), placeholder: t("settings.providers.options.localSpeedPlaceholder") };
  if (option === "speed") return { help: t("settings.providers.options.speedHelp"), placeholder: t("settings.providers.options.speedPlaceholder") };
  if (option === "base_url" && adapter === "ollama_local") return { help: t("settings.providers.options.ollamaUrlHelp"), placeholder: OLLAMA_DEFAULT_URL };
  if (option === "base_url") return { help: t("settings.providers.options.baseUrlHelp"), placeholder: t("settings.providers.fields.adapterDefault") };
  return {};
}

function formatAmount(n: number, locale: Locale): string { return new Intl.NumberFormat(locale, { maximumFractionDigits: 6 }).format(n); }

/**
 * P1's `Field` with a generated control id. `aria-describedby` points at the errors while there are any (the help is
 * hidden then), otherwise at the help. The errors are rendered here because `Field` gives them no id to link.
 */
function ProviderField({ label, help, errors, children }: { label: string; help?: string; errors: string[]; children(id: string, describedBy: string | undefined, invalid: true | undefined): ReactNode }) {
  const id = useId();
  const errorId = `${id}-errors`;
  const hasErrors = errors.length > 0;
  return <Field label={label} htmlFor={id} help={hasErrors ? undefined : help}>
    {children(id, hasErrors ? errorId : help ? `${id}-help` : undefined, hasErrors ? true : undefined)}
    {hasErrors && <div id={errorId} className="flex flex-col gap-1">
      {errors.map((message) => <p key={message} role="alert" className="text-sm text-danger">{message}</p>)}
    </div>}
  </Field>;
}

/** Write-only key form. The typed key lives only in this input and is cleared as soon as it is submitted. */
function ProviderKeyForm({ providerId, keyPresent, disabled, onKeyState }: { providerId: string; keyPresent: boolean; disabled: boolean; onKeyState(present: boolean): void }) {
  const api = useApi();
  const t = useT();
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
  return <form className="flex flex-col gap-3 border-t border-border pt-4" onSubmit={(e) => void save(e)}>
    <Field label={t("settings.providers.key.label", { id: providerId })} htmlFor={id} help={t("settings.providers.key.help")}>
      <div className="flex items-center gap-2">
        <Input id={id} type="password" autoComplete="off" spellCheck={false} value={draft} disabled={busy || disabled} aria-describedby={`${id}-help`}
          placeholder={t(keyPresent ? "settings.providers.key.replacePlaceholder" : "settings.providers.key.pastePlaceholder")} onChange={(e) => setDraft(e.target.value)} />
        <Button type="submit" size="sm" disabled={busy || disabled || draft === ""}>{t("settings.providers.key.save")}</Button>
        {keyPresent && <Button type="button" variant="outline" size="sm" disabled={busy || disabled} onClick={() => setConfirm(true)}>{t("settings.providers.key.delete")}</Button>}
      </div>
    </Field>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    <ConfirmDialog open={confirm} title={t("settings.providers.key.delete")} message={t("settings.providers.key.deleteMessage", { id: providerId })}
      confirmLabel={t("settings.providers.key.delete")} pending={busy} onCancel={() => setConfirm(false)} onConfirm={() => void remove()} />
  </form>;
}

interface FormState { rows: ProviderRow[]; keys: string[] }

/** Providers: model, options, price and daily cap per provider (full-replacement save), plus write-only keys. */
export function ProvidersSection() {
  const api = useApi();
  const t = useT();
  const { locale } = useLocale();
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
      notify(t("settings.providers.savedToast"));
    } catch (e) {
      const err = toApiError(e);
      if (isApiError(err, "VALIDATION_FAILED")) setServerErrors(serverRowErrors(err.fieldErrors));
      setError(err);
    } finally { setSaving(false); }
  }

  const removing = (confirmRemove ? form.rows[form.keys.indexOf(confirmRemove)] : undefined) ?? null;
  // The dialog fades out after the row is gone; keep the last id so its message doesn't go blank while it closes.
  const [shownRemovingId, setShownRemovingId] = useState("");
  if (removing && removing.provider_id !== shownRemovingId) setShownRemovingId(removing.provider_id);

  return <Section icon={Icons.provider} title={t("settings.providers.title")}
    actions={dirty ? <StatusBadge tone="warn">{t("common.screens.unsavedChanges")}</StatusBadge> : undefined}>
    <p className="text-base text-muted">{t("settings.providers.description")}</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {res.loading && !adopted && <LoadingState label={t("settings.providers.loading")} />}
    {adopted && form.rows.length === 0 && <p className="text-base text-muted">{t("settings.providers.empty")}</p>}
    {form.rows.map((row, i) => {
      const key = form.keys[i];
      const view = row.view;
      const caps = view?.capabilities ?? res.data?.adapters?.[row.adapter.trim()] ?? null;
      const isLocal = caps?.local === true;
      const needsKey = !isLocal && caps?.requires_key !== false;
      const unit = view?.billing_unit ?? caps?.billing_unit ?? null;
      const money = t("settings.providers.money");
      const name = view ? t("settings.providers.group", { id: view.provider_id }) : t("settings.providers.newGroup", { number: i + 1 });
      return <div key={key} role="group" aria-label={name} className="flex flex-col gap-4 rounded-lg border border-border bg-surface p-4">
        <div className="flex flex-wrap items-center gap-2">
          <strong className="text-md font-semibold text-text-strong">{view ? view.provider_id : t("settings.providers.newProvider")}</strong>
          {view && <>
            <StatusBadge tone="neutral">{Object.prototype.hasOwnProperty.call(ROLE_LABEL, view.role) ? t(ROLE_LABEL[view.role]) : view.role}</StatusBadge>
            <StatusBadge tone="neutral"><span className="font-mono">{view.adapter}</span></StatusBadge>
            {needsKey && <StatusBadge tone={view.key_present ? "ok" : "warn"}>{t(view.key_present ? "settings.providers.keySaved" : "settings.providers.noKey")}</StatusBadge>}
          </>}
          <div className="ml-auto">
            <IconButton icon={Icons.delete} label="settings.providers.remove" size="sm" disabled={saving} onClick={() => (view ? setConfirmRemove(key) : removeRow(key))} />
          </div>
        </div>
        {!view && <>
          <FieldPair>
            <ProviderField label={t("settings.providers.fields.providerId")} help={t("settings.providers.fields.providerIdHelp")} errors={errorsFor(i, "provider_id", row.provider_id)}>
              {(id, d, invalid) => <Input disabled={saving} id={id} value={row.provider_id} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { provider_id: e.target.value }, "provider_id")} />}
            </ProviderField>
            <ProviderField label={t("settings.providers.fields.role")} errors={errorsFor(i, "role", row.role)}>
              {(id, d, invalid) => <NativeSelect disabled={saving} id={id} value={row.role} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { role: e.target.value as ProviderRow["role"] }, "role")}>
                <option value="translation">{t(ROLE_LABEL.translation)}</option><option value="tts">{t(ROLE_LABEL.tts)}</option></NativeSelect>}
            </ProviderField>
          </FieldPair>
          <ProviderField label={t("settings.providers.fields.adapter")} help={t("settings.providers.fields.adapterHelp")} errors={errorsFor(i, "adapter", row.adapter)}>
            {(id, d, invalid) => <Input disabled={saving} id={id} className="font-mono" value={row.adapter} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { adapter: e.target.value, options: {} }, "adapter")} />}
          </ProviderField>
        </>}
        <ProviderField label={t("settings.providers.fields.model")} errors={errorsFor(i, "model", row.model)}>
          {(id, d, invalid) => <Input disabled={saving} id={id} value={row.model} placeholder={caps?.default_model ?? t("settings.providers.fields.adapterDefault")} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { model: e.target.value }, "model")} />}
        </ProviderField>
        {(caps?.option_keys ?? []).map((opt) => <ProviderField key={opt} label={opt} help={optionHelp(t, row.adapter, opt).help} errors={errorsFor(i, `options.${opt}`, row.options[opt] ?? "")}>
          {(id, d, invalid) => <Input disabled={saving} id={id} placeholder={optionHelp(t, row.adapter, opt).placeholder} inputMode={opt === "speed" ? "decimal" : undefined} value={row.options[opt] ?? ""} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { options: { ...row.options, [opt]: e.target.value } }, `options.${opt}`)} />}
        </ProviderField>)}
        {!isLocal && <FieldPair>
          <ProviderField label={unit ? t("settings.providers.fields.price", { unit }) : t("settings.providers.fields.priceAnyUnit")} help={t("settings.providers.fields.priceHelp", { unit: money })} errors={errorsFor(i, "unit_price", row.unit_price)}>
            {(id, d, invalid) => <Input disabled={saving} id={id} inputMode="decimal" value={row.unit_price} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { unit_price: e.target.value }, "unit_price")} />}
          </ProviderField>
          <ProviderField label={t("settings.providers.fields.dailyCap", { unit: money })} errors={errorsFor(i, "daily_cap", row.daily_cap)}>
            {(id, d, invalid) => <Input disabled={saving} id={id} inputMode="decimal" value={row.daily_cap} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { daily_cap: e.target.value }, "daily_cap")} />}
          </ProviderField>
        </FieldPair>}
        {isLocal && <div className="flex flex-col items-start gap-2 text-base text-text">
          <StatusBadge tone="info">{t("settings.providers.local")}</StatusBadge>
          <p>{view?.availability?.available ? t("settings.providers.available") : view?.availability?.detail ?? t("settings.providers.notChecked")}</p>
          {!view?.availability?.available && row.adapter === "ollama_local" && <p>{t("settings.providers.ollamaPull")} <code className="font-mono">{ollamaPullCommand(row.model && row.model !== "default" ? row.model : caps?.default_model ?? "qwen3:8b")}</code></p>}
          {!view?.availability?.available && row.adapter === "f5_local" && <Link className={LINK} to="/settings?section=models">{t("settings.providers.installF5")}</Link>}
          {!view?.availability?.available && row.adapter === "vizip_local" && <Link className={LINK} to="/settings?section=models">{t("settings.providers.installVizip")}</Link>}
          {!view?.availability?.available && row.adapter === "vieneu_local" && <Link className={LINK} to="/settings?section=models">{t("settings.providers.installVieneu")}</Link>}
        </div>}
        {!isLocal && (view || row.daily_cap.trim() === "") && <div className="flex flex-col gap-2 text-base text-text">
          {view && <span>{t("settings.providers.usageToday", { amount: formatAmount(view.usage_today, locale), unit: money })}</span>}
          {row.daily_cap.trim() === "" && <p className="rounded-md border border-warn-border bg-warn-bg px-3 py-2 text-warn" role="note">{t("settings.providers.noCap")}</p>}
        </div>}
        {view && needsKey && <ProviderKeyForm providerId={view.provider_id} keyPresent={view.key_present} disabled={saving} onKeyState={(p) => setKeyPresent(view.provider_id, p)} />}
      </div>;
    })}
    {adopted && <>
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="outline" disabled={saving} onClick={addRow}><Icons.add aria-hidden="true" />{t("settings.providers.add")}</Button>
        <span className="flex-1" />
        {invalid && <span className="text-sm text-danger">{t("settings.providers.fixFields")}</span>}
        {saved && !dirty && <span className="text-sm text-ok">{t("common.screens.saved")}</span>}
        <Button type="button" disabled={invalid || saving} onClick={() => void save()}>{saving ? t("common.screens.saving") : t("settings.providers.save")}</Button>
      </div>
    </>}
    <ConfirmDialog open={removing !== null} title={t("settings.providers.remove")}
      message={t("settings.providers.removeMessage", { id: removing?.provider_id ?? shownRemovingId })} confirmLabel={t("common.screens.remove")}
      onCancel={() => setConfirmRemove(null)} onConfirm={() => { if (confirmRemove) removeRow(confirmRemove); }} />
  </Section>;
}
