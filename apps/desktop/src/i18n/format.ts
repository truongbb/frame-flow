import type { Locale } from "./types";

const BYTE_UNITS = ["KB", "MB", "GB", "TB"] as const;

/** Bytes below 1024 as `n B`; larger sizes in KB…TB with exactly one fraction digit in the locale's notation. */
export function formatBytes(n: number, locale: Locale): string {
  if (!Number.isFinite(n) || n < 1024) return `${Math.max(0, Math.round(n))} B`;
  let value = n / 1024;
  let unit = 0;
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) { value /= 1024; unit++; }
  const number = new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value);
  return `${number} ${BYTE_UNITS[unit]}`;
}

/** `m:ss` or `h:mm:ss`; `—` when the duration is missing or not finite. The locale is part of the shared signature; the clock format is the same in vi and en. */
// eslint-disable-next-line @typescript-eslint/no-unused-vars
export function formatDurationMs(ms: number | null | undefined, _locale: Locale): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

/** A short date and time; `—` when empty, the input unchanged when it is not a date. */
export function formatUtc(iso: string | null | undefined, locale: Locale): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat(locale, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(d);
}

/** Medium date and time with seconds (job logs); the input unchanged when it is not a date. */
export function formatDateTime(iso: string, locale: Locale): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "medium" }).format(d);
}
