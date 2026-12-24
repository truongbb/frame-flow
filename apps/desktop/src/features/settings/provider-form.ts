import { translate } from "@/i18n";
import type { ProviderSettingsPut, ProviderSettingsResponse, ProviderSettingsView } from "@/lib/api/types";

/** One editable provider. Numbers are kept as the text the user typed. A stored key is never part of a row. */
export interface ProviderRow {
  provider_id: string; role: "translation" | "tts"; adapter: string; model: string;
  options: Record<string, string>; unit_price: string; daily_cap: string;
  /** The saved view; null for a newly added row. */
  view: ProviderSettingsView | null;
}

const PROVIDER_ID = /^[a-z0-9][a-z0-9_-]{0,39}$/;
const num = (v: number | null | undefined): string => (v === null || v === undefined ? "" : String(v));

export function rowFromView(view: ProviderSettingsView): ProviderRow {
  return {
    provider_id: view.provider_id, role: view.role, adapter: view.adapter, model: view.model ?? "",
    options: { ...view.options }, unit_price: num(view.unit_price), daily_cap: num(view.daily_cap), view,
  };
}
export function rowsFromResponse(r: ProviderSettingsResponse): ProviderRow[] { return r.providers.map(rowFromView); }
export function emptyProviderRow(): ProviderRow {
  return { provider_id: "", role: "translation", adapter: "", model: "", options: {}, unit_price: "", daily_cap: "", view: null };
}

function parseAmount(text: string): number | null { return text.trim() === "" ? null : Number(text.trim()); }

/** What the adapter uses for a field that is left empty. */
export interface ProviderDefaults { model: string; options: Record<string, string> }

/**
 * Text equal to the default counts as "left empty" unless the server already stored it explicitly, so a field that
 * merely shows its default is never saved as a choice.
 */
function withoutDefaults(row: ProviderRow, defaults: ProviderDefaults): ProviderRow {
  const implicit = (value: string, stored: string | null | undefined, fallback: string | undefined) => !stored && value.trim() === fallback;
  return {
    ...row,
    model: implicit(row.model, row.view?.model, defaults.model) ? "" : row.model,
    options: Object.fromEntries(Object.entries(row.options).filter(([k, v]) => !implicit(v, row.view?.options?.[k], defaults.options[k]))),
  };
}

/** Exactly the ProviderSettingsItem fields; empty option values are left out. */
export function toProviderSettingsPut(rows: ProviderRow[], defaultsOf?: (row: ProviderRow) => ProviderDefaults): ProviderSettingsPut {
  return {
    providers: rows.map((r) => (defaultsOf ? withoutDefaults(r, defaultsOf(r)) : r)).map((r) => ({
      provider_id: r.provider_id.trim(),
      role: r.role,
      adapter: r.adapter.trim(),
      model: r.model.trim() === "" ? null : r.model.trim(),
      options: Object.fromEntries(Object.entries(r.options).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, v.trim()])),
      unit_price: parseAmount(r.unit_price),
      daily_cap: parseAmount(r.daily_cap),
    })),
  };
}

function amountError(text: string): string | null {
  if (text.trim() === "") return null;
  const n = Number(text.trim());
  if (!Number.isFinite(n)) return translate("settings.providers.validation.number");
  return n < 0 ? translate("settings.providers.validation.nonNegative") : null;
}

/** Client-side checks keyed like M4's field_errors ("providers.<i>.<field>"); messages are in the active locale. */
export function validateProviderRows(rows: ProviderRow[]): Record<string, string> {
  const errors: Record<string, string> = {};
  const seen = new Set<string>();
  rows.forEach((r, i) => {
    const id = r.provider_id.trim();
    if (!PROVIDER_ID.test(id)) errors[`providers.${i}.provider_id`] = translate("settings.providers.validation.providerId");
    else if (seen.has(id)) errors[`providers.${i}.provider_id`] = translate("settings.providers.validation.providerIdUnique");
    seen.add(id);
    if (r.adapter.trim() === "") errors[`providers.${i}.adapter`] = translate("settings.providers.validation.adapter");
    for (const field of ["unit_price", "daily_cap"] as const) {
      const message = amountError(r[field]);
      if (message) errors[`providers.${i}.${field}`] = message;
    }
  });
  return errors;
}

/** Server field_errors keyed by row: "providers.1.adapter" and "body.providers.1.adapter" both map to row 1, field "adapter". */
export function serverRowErrors(fieldErrors: Record<string, string[]>): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const [key, messages] of Object.entries(fieldErrors)) {
    const path = key.startsWith("body.") ? key.slice(5) : key;
    if (path.startsWith("providers.")) out[path] = [...(out[path] ?? []), ...messages];
  }
  return out;
}
