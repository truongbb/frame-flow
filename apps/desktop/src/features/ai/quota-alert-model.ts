import { paths } from "@/app/paths";
import type { MessageKey } from "@/i18n";
import type { Locale } from "@/i18n/types";
import type { ApiLike } from "@/lib/api/api-like";
import type { AIQuotaStatus } from "@/lib/api/types";

export const QUOTA_POLL_MS = 25_000;
export const QUOTA_DEBOUNCE_MS = 1_000;

export type QuotaUsage = NonNullable<AIQuotaStatus["usage"]>;
export type QuotaWindow = QuotaUsage["windows"][number];

export function getAIQuotaStatus(api: ApiLike): Promise<AIQuotaStatus> {
  return api.get<AIQuotaStatus>("/ai-quota-status");
}

/** One tiny request on the workflow's connection, so the provider's quota headers are read again. */
export function checkAIQuota(api: ApiLike): Promise<AIQuotaStatus> {
  return api.post<AIQuotaStatus>("/ai-quota-status/check");
}

/**
 * Where "Switch connection" goes: with several connections turned on the workflow's choice is the place to pick
 * another one; with a single one there is nothing to pick, so its configuration opens (a new key, or a second connection).
 */
export function quotaSwitchPath(status: Pick<AIQuotaStatus, "enabled_connections">): string {
  const section = status.enabled_connections > 1 ? "workflow" : "ai-connections";
  return `${paths.settings}?section=${section}`;
}

/** The name of a window by its length: 5 hours and a week are the common ones, as the Claude Code and Codex CLIs show. */
export function windowLabel(minutes: number | null): { key: MessageKey; params?: Record<string, number> } {
  if (minutes === null || minutes <= 0) return { key: "quotaAlert.windowGeneric" };
  if (minutes === 300) return { key: "quotaAlert.window5h" };
  if (minutes === 10_080) return { key: "quotaAlert.windowWeekly" };
  if (minutes % 1_440 === 0) return { key: "quotaAlert.windowDays", params: { days: minutes / 1_440 } };
  return { key: "quotaAlert.windowHours", params: { hours: Math.max(1, Math.round(minutes / 60)) } };
}

/** The share of a window that is left, 0–100; null when the provider gave no used share. */
export function percentLeft(usedPercent: number | null): number | null {
  if (usedPercent === null || !Number.isFinite(usedPercent)) return null;
  return Math.min(100, Math.max(0, Math.round(100 - usedPercent)));
}

/** A reset or retry time for people: the clock time today, otherwise the weekday and the time. */
export function formatWhen(iso: string, now: Date, locale: Locale): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  const sameDay = when.toDateString() === now.toDateString();
  return new Intl.DateTimeFormat(locale, sameDay
    ? { hour: "2-digit", minute: "2-digit" }
    : { weekday: "short", hour: "2-digit", minute: "2-digit" }).format(when);
}

export function formatCount(value: number, locale: Locale): string {
  return new Intl.NumberFormat(locale).format(Math.round(value));
}
