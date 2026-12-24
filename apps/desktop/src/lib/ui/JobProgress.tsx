import { useEffect, useState, type ReactNode } from "react";
import { useT } from "@/i18n";

function elapsedLabel(startedAt: string | null | undefined, now: number): string {
  const start = startedAt ? Date.parse(startedAt) : NaN;
  if (!Number.isFinite(start)) return "";
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  const minutes = Math.floor(seconds / 60);
  const pad = (n: number) => String(n).padStart(2, "0");
  return minutes >= 60 ? `${Math.floor(minutes / 60)}:${pad(minutes % 60)}:${pad(seconds % 60)}` : `${pad(minutes)}:${pad(seconds % 60)}`;
}

/** Queued/unknown progress is indeterminate; never invent a percentage. `bar={false}` leaves only the text line, for a caller that draws the progress itself. */
export function JobProgress({ label, progress, action, detail = label, startedAt, bar = true }: { label: string; bar?: boolean; progress?: number | null; action?: ReactNode; detail?: string; startedAt?: string | null }) {
  const t = useT();
  const [now, setNow] = useState(() => Date.now());
  const hasStart = !!startedAt && Number.isFinite(Date.parse(startedAt));
  useEffect(() => {
    if (!hasStart) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasStart]);
  const elapsed = elapsedLabel(startedAt, now);
  const message = detail.replace(/^(?:(?:Download(?:ing)?|Subtitle extraction|Translation|Vietnamese voice|Preview render|Render)\s*·\s*)+/i, "").trim();
  const pureTitle = /^(running|created|queued)$/i.test(message);
  const status = pureTitle ? "" : message;
  const initializing = /^Initializing\b/i.test(message);
  const value = progress == null || !Number.isFinite(progress) || initializing ? null : Math.max(0, Math.min(1, progress));
  const percent = value === null ? "" : `${Math.round(value * 100)}%`;
  // `job-progress-detail` is a stable hook for tests (library.test.tsx); the styling is the utilities.
  const line = (status || percent || elapsed) && <small className="job-progress-detail block text-sm/snug tabular-nums wrap-anywhere text-muted-strong">
    {[status, percent].filter(Boolean).join(" · ")}{(status || percent) && elapsed ? " · " : ""}
    {elapsed && <span className="whitespace-nowrap" aria-label={t("common.p2.elapsedTime")}>{t("common.p2.elapsed", { time: elapsed })}</span>}
  </small>;
  if (!bar) return <div className="flex items-center justify-between gap-2 text-sm text-muted-strong">
    <div className="min-w-0">{line}</div>
    {action}
  </div>;
  return <div className="flex flex-col gap-1 text-sm text-muted-strong">
    <div className="flex w-full items-center gap-2.5">
      {value === null
        ? <div role="progressbar" aria-label={label} aria-valuetext={initializing ? message : t("common.p2.waitingProgress")}
            className="h-2 w-0 min-w-0 flex-1 rounded-full bg-accent-solid/40 motion-safe:animate-pulse" />
        : <progress value={value} max={1} aria-label={label}
            className="h-2 w-0 min-w-0 flex-1 appearance-none overflow-hidden rounded-full border-0 bg-surface-3 [&::-moz-progress-bar]:bg-accent-solid [&::-webkit-progress-bar]:bg-surface-3 [&::-webkit-progress-value]:rounded-full [&::-webkit-progress-value]:bg-accent-solid" />}
      {action}
    </div>
    {line}
  </div>;
}
