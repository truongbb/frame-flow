// Migration delegates: these read the active locale. New code imports from `@/i18n/format` with an explicit locale; P4 removes this file.
import { getLocale } from "@/i18n";
import * as i18n from "@/i18n/format";

export function formatDurationMs(ms: number | null | undefined): string { return i18n.formatDurationMs(ms, getLocale()); }
export function formatBytes(n: number): string { return i18n.formatBytes(n, getLocale()); }
export function formatUtc(iso: string | null | undefined): string { return i18n.formatUtc(iso, getLocale()); }
