import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { IconButton } from "@/components/app/IconButton";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { hasMessage, useLocale, useT, type Locale, type MessageKey, type T } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { ProviderSettingsResponse, ProviderSettingsView } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { useModelInstallStore } from "./model-install-store";
import { deleteProviderKey, getProviderSettings, putProviderKey, putProviderSettings } from "./api";
import { emptyProviderRow, rowsFromResponse, serverRowErrors, toProviderSettingsPut, validateProviderRows, type ProviderDefaults, type ProviderRow } from "./provider-form";
import { PendingChargesSection } from "./PendingChargesSection";

/** The API has no currency field: amounts are shown in the literal "configured monetary unit" (`settings.providers.money`). */
const ROLE_LABEL: Record<ProviderRow["role"], MessageKey> = { translation: "settings.providers.roles.translation", tts: "settings.providers.roles.tts" };
const ROLE_TONE: Record<ProviderRow["role"], { role: "accent" | "info"; adapter: "accent" | "info"; icon: LucideIcon }> = {
  tts: { role: "accent", adapter: "info", icon: Icons.voice },
  translation: { role: "info", adapter: "accent", icon: Icons.translate },
};
/** Voice first, then translation; a role this UI does not know comes last. */
const GROUPS: { id: ProviderRow["role"] | "other"; title: MessageKey }[] = [
  { id: "tts", title: "settings.providers.groups.tts" },
  { id: "translation", title: "settings.providers.groups.translation" },
  { id: "other", title: "settings.providers.groups.other" },
];
const knownRole = (role: string): role is ProviderRow["role"] => Object.prototype.hasOwnProperty.call(ROLE_LABEL, role);
const OLLAMA_DEFAULT_URL = "http://127.0.0.1:11434";
/** A shell command, not UI copy: it stays the same in every language. */
const ollamaPullCommand = (model: string) => `ollama pull ${model}`;
const LINK = "text-base text-accent-strong underline-offset-4 hover:underline";

function optionLabel(t: T, option: string): string {
  const key = `settings.providers.options.labels.${option}`;
  return hasMessage(key) ? t(key) : option;
}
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
    try { onKeyState((await putProviderKey(api, providerId, value)).key_present); notify(t("settings.toasts.keySaved")); }
    catch (err) { setError(toApiError(err)); }
    finally { setBusy(false); }
  }
  async function remove() {
    setBusy(true); setError(null);
    try { onKeyState((await deleteProviderKey(api, providerId)).key_present); setConfirm(false); notify(t("settings.toasts.keyRemoved")); }
    catch (err) { setConfirm(false); setError(toApiError(err)); }
    finally { setBusy(false); }
  }
  return <form className="flex flex-col gap-3 border-t border-border pt-3" onSubmit={(e) => void save(e)}>
    <Field label={t("settings.providers.key.label", { id: providerId })} htmlFor={id} help={t("settings.providers.key.help")}>
      <div className="flex items-center gap-2">
        <Input id={id} type="password" autoComplete="off" spellCheck={false} value={draft} disabled={busy || disabled} aria-describedby={`${id}-help`}
          placeholder={t(keyPresent ? "settings.providers.key.replacePlaceholder" : "settings.providers.key.pastePlaceholder")} onChange={(e) => setDraft(e.target.value)} />
        <Button type="submit" size="sm" disabled={busy || disabled || draft === ""}>{t("settings.providers.key.save")}</Button>
        {keyPresent && <IconButton icon={Icons.delete} label="settings.providers.key.delete" variant="destructive" size="sm" disabled={busy || disabled} onClick={() => setConfirm(true)} />}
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
  /** The field being typed in: while it is empty it shows nothing instead of jumping back to its default. */
  const [typing, setTyping] = useState<string | null>(null);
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

  // Installing or removing a local model changes which voices are ready. Only that is refreshed, so unsaved edits stay.
  const installed = useModelInstallStore((s) => s.installed);
  const seenInstalled = useRef(installed);
  useEffect(() => {
    const before = seenInstalled.current;
    seenInstalled.current = installed;
    if (before === null || before === installed) return;
    let current = true;
    getProviderSettings(api).then((next) => {
      if (!current) return;
      const availability = new Map(next.providers.map((p) => [p.provider_id, p.availability]));
      setForm((f) => ({ ...f, rows: f.rows.map((r) => {
        const now = r.view && availability.get(r.view.provider_id);
        return r.view && now ? { ...r, view: { ...r.view, availability: now } } : r;
      }) }));
    }, (e: unknown) => { if (current) setError(toApiError(e)); });
    return () => { current = false; };
  }, [api, installed]);

  const local = validateProviderRows(form.rows);
  const localReadinessPending = form.rows.some((row) =>
    ["f5_local", "vizip_local"].includes(row.adapter) &&
    /still installing|tts-local package/.test(row.view?.availability?.detail ?? ""),
  );
  // The optional engine wheels install in the sidecar after the app opens. Keep
  // the provider badges live while that background install is finishing so a
  // successful install is reflected without a restart or a manual tab switch.
  useEffect(() => {
    if (!localReadinessPending) return;
    let active = true;
    let pending = false;
    const refresh = () => {
      if (pending) return;
      pending = true;
      void getProviderSettings(api).then((next) => {
        if (!active) return;
        const availability = new Map(next.providers.map((p) => [p.provider_id, p.availability]));
        setForm((f) => ({ ...f, rows: f.rows.map((r) => {
          const now = r.view && availability.get(r.view.provider_id);
          return r.view && now ? { ...r, view: { ...r.view, availability: now } } : r;
        }) }));
      }).catch(() => undefined).finally(() => { pending = false; });
    };
    const timer = window.setInterval(refresh, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, [api, localReadinessPending]);
  const invalid = Object.keys(local).length > 0;
  const capsOf = (row: ProviderRow): ProviderSettingsView["capabilities"] | null => row.view?.capabilities ?? res.data?.adapters?.[row.adapter.trim()] ?? null;
  const defaultsOf = (row: ProviderRow): ProviderDefaults => {
    const caps = capsOf(row);
    return { model: caps?.default_model ?? "", options: caps?.option_defaults ?? {} };
  };
  const body = toProviderSettingsPut(form.rows, defaultsOf);
  const dirty = adopted !== undefined && JSON.stringify(body) !== JSON.stringify(toProviderSettingsPut(rowsFromResponse(adopted), defaultsOf));

  function edit(i: number, patch: Partial<ProviderRow>, field: string) {
    setForm((f) => ({ ...f, rows: f.rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) }));
    setTyping(`${form.keys[i]}.${field}`);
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
  /** An empty field shows the default the adapter will use, except while the user is typing in it. */
  const displayed = (i: number, field: string, value: string, fallback: string | undefined) =>
    value === "" && typing !== `${form.keys[i]}.${field}` ? fallback ?? "" : value;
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
      res.setData(await putProviderSettings(api, body));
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

  const hasPaid = adopted?.providers.some((p) => p.capabilities?.local !== true) === true;

  function card(row: ProviderRow, i: number) {
    const key = form.keys[i];
    const view = row.view;
    const caps = capsOf(row);
    const defaults = defaultsOf(row);
    const isLocal = caps?.local === true;
    const needsKey = !isLocal && caps?.requires_key !== false;
    const unit = view?.billing_unit ?? caps?.billing_unit ?? null;
    const money = t("settings.providers.money");
    const name = view ? t("settings.providers.group", { id: view.provider_id }) : t("settings.providers.newGroup", { number: i + 1 });
    const tone = view && knownRole(view.role) ? ROLE_TONE[view.role] : null;
    const availability = view?.availability;
    const options = caps?.option_keys ?? [];
    // Two inputs per row; with an odd number the model takes a row of its own, so no cell stays empty.
    const oddFields = (1 + options.length + (isLocal ? 0 : 2)) % 2 === 1;
    return <div key={key} role="group" aria-label={name} className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-md font-semibold text-text-strong">{view ? view.provider_id : t("settings.providers.newProvider")}</strong>
        {view && <>
          <StatusBadge tone={tone?.role ?? "neutral"} icon={tone?.icon}>{knownRole(view.role) ? t(ROLE_LABEL[view.role]) : view.role}</StatusBadge>
          <StatusBadge tone={tone?.adapter ?? "neutral"}><span className="font-mono">{view.adapter}</span></StatusBadge>
          {needsKey && <StatusBadge tone={view.key_present ? "ok" : "warn"}>{t(view.key_present ? "settings.providers.keySaved" : "settings.providers.noKey")}</StatusBadge>}
        </>}
        {isLocal && <>
          <StatusBadge tone="info">{t("settings.providers.local")}</StatusBadge>
          {availability?.available ? <StatusBadge tone="ok">{t("settings.providers.available")}</StatusBadge>
            : availability ? <StatusBadge tone="warn">{t("settings.providers.notReady")}</StatusBadge>
              : <StatusBadge tone="neutral">{t("settings.providers.notChecked")}</StatusBadge>}
        </>}
        <div className="ml-auto">
          <IconButton icon={Icons.delete} label="settings.providers.remove" variant="destructive" size="sm" disabled={saving} onClick={() => (view ? setConfirmRemove(key) : removeRow(key))} />
        </div>
      </div>
      {isLocal && !availability?.available && <div className="flex flex-col items-start gap-1 text-base text-text">
        {availability?.detail && <p>{engineText(t, availability.detail)}</p>}
        {row.adapter === "ollama_local" && <p>{t("settings.providers.ollamaPull")} <code className="font-mono">{ollamaPullCommand(row.model && row.model !== "default" ? row.model : caps?.default_model ?? "qwen3:8b")}</code></p>}
        {row.adapter === "f5_local" && <Link className={LINK} to="/settings?section=models">{t("settings.providers.installF5")}</Link>}
        {row.adapter === "vizip_local" && <Link className={LINK} to="/settings?section=models">{t("settings.providers.installVizip")}</Link>}
        {row.adapter === "vieneu_local" && <Link className={LINK} to="/settings?section=models">{t("settings.providers.installVieneu")}</Link>}
      </div>}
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
      <FieldPair>
        <div className={oddFields ? "col-span-2" : "contents"}>
          <ProviderField label={t("settings.providers.fields.model")} errors={errorsFor(i, "model", row.model)}>
            {(id, d, invalid) => <Input disabled={saving} id={id} value={displayed(i, "model", row.model, defaults.model)} placeholder={defaults.model || t("settings.providers.fields.adapterDefault")} aria-invalid={invalid} aria-describedby={d}
              onBlur={() => setTyping(null)} onChange={(e) => edit(i, { model: e.target.value }, "model")} />}
          </ProviderField>
        </div>
        {options.map((opt) => <ProviderField key={opt} label={optionLabel(t, opt)} help={optionHelp(t, row.adapter, opt).help} errors={errorsFor(i, `options.${opt}`, row.options[opt] ?? "")}>
          {(id, d, invalid) => <Input disabled={saving} id={id} placeholder={optionHelp(t, row.adapter, opt).placeholder} inputMode={opt === "speed" ? "decimal" : undefined} value={displayed(i, `options.${opt}`, row.options[opt] ?? "", defaults.options[opt])} aria-invalid={invalid} aria-describedby={d}
            onBlur={() => setTyping(null)} onChange={(e) => edit(i, { options: { ...row.options, [opt]: e.target.value } }, `options.${opt}`)} />}
        </ProviderField>)}
        {!isLocal && <>
          <ProviderField label={unit ? t("settings.providers.fields.price", { unit }) : t("settings.providers.fields.priceAnyUnit")} help={t("settings.providers.fields.priceHelp", { unit: money })} errors={errorsFor(i, "unit_price", row.unit_price)}>
            {(id, d, invalid) => <Input disabled={saving} id={id} inputMode="decimal" value={row.unit_price} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { unit_price: e.target.value }, "unit_price")} />}
          </ProviderField>
          <ProviderField label={t("settings.providers.fields.dailyCap", { unit: money })} errors={errorsFor(i, "daily_cap", row.daily_cap)}>
            {(id, d, invalid) => <Input disabled={saving} id={id} inputMode="decimal" value={row.daily_cap} aria-invalid={invalid} aria-describedby={d} onChange={(e) => edit(i, { daily_cap: e.target.value }, "daily_cap")} />}
          </ProviderField>
        </>}
      </FieldPair>
      {!isLocal && (view || row.daily_cap.trim() === "") && <div className="flex flex-col gap-2 text-base text-text">
        {view && <span>{t("settings.providers.usageToday", { amount: formatAmount(view.usage_today, locale), unit: money })}</span>}
        {row.daily_cap.trim() === "" && <p className="rounded-md border border-warn-border bg-warn-bg px-3 py-2 text-warn" role="note">{t("settings.providers.noCap")}</p>}
      </div>}
      {view && needsKey && <ProviderKeyForm providerId={view.provider_id} keyPresent={view.key_present} disabled={saving} onKeyState={(p) => setKeyPresent(view.provider_id, p)} />}
    </div>;
  }

  return <div className="flex flex-col gap-6">
    <Section icon={Icons.provider} title={t("settings.providers.title")}
      actions={dirty ? <StatusBadge tone="warn">{t("common.screens.unsavedChanges")}</StatusBadge> : undefined}>
      <p className="text-base text-muted">{t("settings.providers.description")}</p>
      <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
      {res.loading && !adopted && <LoadingState label={t("settings.providers.loading")} />}
      {adopted && form.rows.length === 0 && <p className="text-base text-muted">{t("settings.providers.empty")}</p>}
      {/* Rows keep their position in the submitted list (server errors point at it); only the display is grouped. */}
      {/* One flat list, so a new row that changes role moves between groups without being remounted. */}
      {GROUPS.flatMap(({ id, title }) => {
        const cards = form.rows.flatMap((row, i) => ((knownRole(row.role) ? row.role : "other") === id ? [card(row, i)] : []));
        return cards.length > 0 ? [<h3 key={`group:${id}`} className="text-base font-semibold text-text-strong">{t(title)}</h3>, ...cards] : [];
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
    </Section>
    {/* Only a provider that bills can leave a request whose charge is unknown, but it may have been removed since. */}
    <PendingChargesSection onlyIfAny={!hasPaid} />
  </div>;
}
