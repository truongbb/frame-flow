import { useEffect, useState } from "react";

function elapsedLabel(startedAt: string | null | undefined, now: number): string {
  const start = startedAt ? Date.parse(startedAt) : NaN;
  if (!Number.isFinite(start)) return "";
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  const minutes = Math.floor(seconds / 60);
  const pad = (n: number) => String(n).padStart(2, "0");
  return minutes >= 60 ? `${Math.floor(minutes / 60)}:${pad(minutes % 60)}:${pad(seconds % 60)}` : `${pad(minutes)}:${pad(seconds % 60)}`;
}

/** Queued/unknown progress is indeterminate; never invent a percentage. */
export function JobProgress({ label, progress, action, detail = label, startedAt }: { label: string; progress?: number | null; action?: import("react").ReactNode; detail?: string; startedAt?: string | null }) {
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
  return <div className="job-progress"><div className="progress-with-action">
    {value === null ? <div className="progress-indeterminate" role="progressbar" aria-label={label} aria-valuetext={initializing ? message : "Waiting for progress"} />
      : <progress value={value} max={1} aria-label={label} />}{action}</div>
    {(status || percent || elapsed) && <small className="job-progress-detail">{[status, percent].filter(Boolean).join(" · ")}{(status || percent) && elapsed ? " · " : ""}{elapsed && <span className="job-progress-elapsed" aria-label="Elapsed time">Elapsed {elapsed}</span>}</small>}
  </div>;
}
