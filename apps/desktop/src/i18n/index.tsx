import { useEffect, useMemo, useState, type ReactNode } from "react";
import { en } from "./en";
import { vi } from "./vi";
import { getLocale, setActiveLocale, useLocaleStore } from "./store";
import type { Locale, MessageKey, Messages, Params, PluralKey, T } from "./types";

export type { Locale, MessageKey, Messages, Params, PluralKey, T } from "./types";
export { LOCALE_STORAGE_KEY, getLocale, readStoredLocale, setActiveLocale } from "./store";

const CATALOGUES: Record<Locale, Messages> = { vi, en };

function lookup(locale: Locale, key: string): unknown {
  let node: unknown = CATALOGUES[locale];
  for (const part of key.split(".")) {
    if (node === null || typeof node !== "object" || !Object.prototype.hasOwnProperty.call(node, part)) return undefined;
    node = (node as Record<string, unknown>)[part];
  }
  return node;
}

function interpolate(message: string, params?: Params): string {
  if (!params) return message;
  return message.replace(/\{(\w+)\}/g, (match, name: string) => (Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match));
}

export function hasMessage(key: string): key is MessageKey {
  return typeof lookup("vi", key) === "string";
}

/** Translates in an explicit locale; a key that is not a message comes back unchanged. */
export function translateIn(locale: Locale, key: MessageKey, params?: Params): string {
  const message = lookup(locale, key);
  return typeof message === "string" ? interpolate(message, params) : key;
}

/** Non-React translator: reads the active locale at call time. */
export function translate(key: MessageKey, params?: Params): string {
  return translateIn(getLocale(), key, params);
}

function pluralIn(locale: Locale, key: PluralKey, count: number, params?: Params): string {
  const entry = lookup(locale, key);
  if (entry === null || typeof entry !== "object") return key;
  const forms = entry as Record<string, unknown>;
  const message = forms[new Intl.PluralRules(locale).select(count)] ?? forms.other;
  if (typeof message !== "string") return key;
  return interpolate(message, { ...params, count: new Intl.NumberFormat(locale).format(count) });
}

function makeT(locale: Locale): T {
  const t = (key: MessageKey, params?: Params) => translateIn(locale, key, params);
  return Object.assign(t, { plural: (key: PluralKey, count: number, params?: Params) => pluralIn(locale, key, count, params) });
}

export function LocaleProvider({ initialLocale, children }: { initialLocale?: Locale; children: ReactNode }) {
  // Set the initial locale before the first render so the first paint is already in it.
  useState(() => { if (initialLocale) setActiveLocale(initialLocale); return null; });
  const locale = useLocaleStore((s) => s.locale);
  useEffect(() => { document.documentElement.lang = locale; }, [locale]);
  return <>{children}</>;
}

export function useLocale(): { locale: Locale; setLocale(l: Locale): void } {
  const locale = useLocaleStore((s) => s.locale);
  return useMemo(() => ({ locale, setLocale: (l: Locale) => setActiveLocale(l, { persist: true }) }), [locale]);
}

export function useT(): T {
  const locale = useLocaleStore((s) => s.locale);
  return useMemo(() => makeT(locale), [locale]);
}
