import { create } from "zustand";
import type { Locale } from "./types";

export const LOCALE_STORAGE_KEY = "frameflow.locale";

/** The saved locale, or `"vi"` when storage is empty, holds anything else, or cannot be read. */
export function readStoredLocale(): Locale {
  try {
    const saved = localStorage.getItem(LOCALE_STORAGE_KEY);
    return saved === "vi" || saved === "en" ? saved : "vi";
  } catch {
    return "vi";
  }
}

interface LocaleState { locale: Locale }

export const useLocaleStore = create<LocaleState>()(() => ({ locale: readStoredLocale() }));

export function getLocale(): Locale {
  return useLocaleStore.getState().locale;
}

/** Sets the active locale; with `persist` it is also saved (a storage failure keeps the locale for this session). */
export function setActiveLocale(locale: Locale, opts: { persist?: boolean } = {}): void {
  useLocaleStore.setState({ locale });
  if (!opts.persist) return;
  try { localStorage.setItem(LOCALE_STORAGE_KEY, locale); } catch { /* The locale still applies for this session. */ }
}
