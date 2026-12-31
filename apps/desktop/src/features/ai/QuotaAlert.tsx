import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useSyncOptional } from "@/features/jobs/sync-context";
import { useLocale, useT, type T } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { AIQuotaStatus } from "@/lib/api/types";
import { cn } from "@/lib/utils";
import {
  checkAIQuota, formatCount, formatWhen, getAIQuotaStatus, percentLeft, QUOTA_DEBOUNCE_MS, QUOTA_POLL_MS,
  quotaSwitchPath, windowLabel, type QuotaUsage,
} from "./quota-alert-model";

type Locale = ReturnType<typeof useLocale>["locale"];

/**
 * Header indicator for the AI connection the workflow uses, next to the Update button: green while quota is
 * available, red while AI runs are stopped because it ran out. Clicking opens the provider's remaining quota of the
 * current window (as far as it reported it), and, when exhausted, a button to pick another connection.
 */
export function QuotaAlert() {
  const t = useT();
  const { locale } = useLocale();
  const navigate = useNavigate();
  const api = useApi();
  const generation = useGeneration();
  const engine = useSyncOptional();
  const [status, setStatus] = useState<AIQuotaStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [checking, setChecking] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);

  // Each request gets a number: an older answer (a poll that started before a check) never
  // replaces a newer one.
  const seq = useRef(0);
  const applied = useRef(0);
  const apply = (n: number, next: AIQuotaStatus) => {
    if (n < applied.current) return;
    applied.current = n;
    setStatus(next);
  };

  useEffect(() => {
    let stopped = false;
    let debounce: ReturnType<typeof setTimeout> | undefined;
    function refresh(): void {
      const n = ++seq.current;
      getAIQuotaStatus(api).then(
        (next) => { if (!stopped) apply(n, next); },
        () => undefined, // The engine may be restarting; the next poll asks again.
      );
    }
    refresh();
    const timer = setInterval(refresh, QUOTA_POLL_MS);
    // An AI run that stops is not a job event of its own, but jobs around it change state: ask soon after.
    const off = engine?.onJobEvent((event) => {
      if (event.event_type !== "state_changed") return;
      clearTimeout(debounce);
      debounce = setTimeout(refresh, QUOTA_DEBOUNCE_MS);
    });
    return () => { stopped = true; clearInterval(timer); clearTimeout(debounce); off?.(); };
  }, [api, generation, engine]);

  if (!status || status.connection_id === null) return null;
  const label = status.label ?? t("quotaAlert.unnamed");
  const exhausted = status.exhausted;

  async function check(): Promise<void> {
    setChecking(true);
    setCheckFailed(false);
    const n = ++seq.current;
    try {
      const next = await checkAIQuota(api);
      apply(n, next);
      if (next.check_error) setCheckFailed(true);
    } catch {
      setCheckFailed(true);
    } finally {
      setChecking(false);
    }
  }

  const message = status.runs_affected > 1
    ? t("quotaAlert.messageMany", { label, count: status.runs_affected })
    : t("quotaAlert.message", { label });
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="quota-indicator"
          data-state-quota={exhausted ? "exhausted" : "available"}
          aria-label={t("quotaAlert.triggerLabel", { label })}
          className={cn(
            "inline-flex h-7 min-w-0 max-w-48 items-center gap-1.5 rounded-md border px-2 text-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-accent/40",
            exhausted ? "border-danger-border bg-danger-bg text-danger" : "border-ok-border bg-ok-bg text-ok",
          )}
        >
          {exhausted
            ? <Icons.warning aria-hidden="true" className="size-3.5 shrink-0" />
            : <span aria-hidden="true" className="block size-2 shrink-0 rounded-full bg-current" />}
          <span className="min-w-0 truncate max-md:hidden">{exhausted ? t("quotaAlert.exhausted") : label}</span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="flex w-80 max-w-full flex-col gap-3">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="text-xs text-muted">{t("quotaAlert.title")}</p>
            <p className="truncate text-md font-semibold text-text-strong" title={label}>{label}</p>
          </div>
          <span className={cn("shrink-0 rounded-full border px-2 py-0.5 text-xs font-medium", exhausted ? "border-danger-border bg-danger-bg text-danger" : "border-ok-border bg-ok-bg text-ok")}>
            {exhausted ? t("quotaAlert.exhausted") : t("quotaAlert.available")}
          </span>
        </div>
        {exhausted && (
          <div role="alert" className="flex flex-col gap-2 rounded-md border border-danger-border bg-danger-bg p-2 text-sm text-danger">
            <p>{message}</p>
            <Button type="button" size="sm" variant="outline" className="self-start" onClick={() => { setOpen(false); navigate(quotaSwitchPath(status)); }}>
              {t("quotaAlert.switch")}
            </Button>
          </div>
        )}
        {status.usage && <UsageDetails usage={status.usage} t={t} locale={locale} />}
        <div className="flex items-center justify-between gap-2 border-t border-border pt-2">
          <span className="min-w-0 truncate text-xs text-muted">
            {checkFailed ? <span className="text-danger">{t("quotaAlert.checkFailed")}</span> : status.usage?.captured_at ? t("quotaAlert.updated", { when: formatWhen(status.usage.captured_at, new Date(), locale) }) : null}
          </span>
          <Button type="button" size="sm" variant="outline" disabled={checking} onClick={() => { void check(); }}>
            {checking ? t("quotaAlert.checking") : t("quotaAlert.check")}
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

function UsageDetails({ usage, t, locale }: { usage: QuotaUsage; t: T; locale: Locale }) {
  const now = new Date();
  if (!usage.reported) {
    return (
      <div className="flex flex-col gap-1 text-sm text-muted-strong">
        <p>{t("quotaAlert.notReported")}</p>
        <p className="text-xs text-muted">
          {usage.last_success_at ? t("quotaAlert.lastSuccess", { when: formatWhen(usage.last_success_at, now, locale) }) : t("quotaAlert.noSuccess")}
        </p>
      </div>
    );
  }
  return (
    <ul className="flex flex-col gap-2 text-sm text-text-body">
      {usage.windows.map((w) => {
        const left = percentLeft(w.used_percent);
        const name = windowLabel(w.window_minutes);
        return (
          <li key={w.name} className="flex flex-col gap-1">
            <div className="flex items-baseline justify-between gap-2">
              <span className="font-medium">{t(name.key, name.params)}</span>
              <span className="text-muted-strong">
                {left !== null && t("quotaAlert.left", { percent: left })}
                {left !== null && w.resets_at ? " · " : ""}
                {w.resets_at && t("quotaAlert.resets", { when: formatWhen(w.resets_at, now, locale) })}
              </span>
            </div>
            {left !== null && (
              <progress value={left} max={100} aria-label={t(name.key, name.params)} className={cn("h-1.5 w-full", left > 15 ? "accent-ok" : "accent-danger")} />
            )}
          </li>
        );
      })}
      {usage.requests && <CountLine limit={usage.requests} kind="requests" t={t} now={now} locale={locale} />}
      {usage.tokens && <CountLine limit={usage.tokens} kind="tokens" t={t} now={now} locale={locale} />}
      {usage.retry_at && Date.parse(usage.retry_at) > now.getTime() && <li className="text-muted-strong">{t("quotaAlert.retryAt", { when: formatWhen(usage.retry_at, now, locale) })}</li>}
      {usage.quota_ids.length > 0 && <li className="break-words text-xs text-muted">{t("quotaAlert.quotaIds", { ids: usage.quota_ids.join(", ") })}</li>}
    </ul>
  );
}

function CountLine({ limit, kind, t, now, locale }: { limit: NonNullable<QuotaUsage["requests"]>; kind: "requests" | "tokens"; t: T; now: Date; locale: Locale }) {
  if (limit.remaining === null) return null;
  const remaining = formatCount(limit.remaining, locale);
  const text = limit.limit !== null
    ? t(kind === "requests" ? "quotaAlert.requestsLeft" : "quotaAlert.tokensLeft", { remaining, limit: formatCount(limit.limit, locale) })
    : t(kind === "requests" ? "quotaAlert.requestsLeftOnly" : "quotaAlert.tokensLeftOnly", { remaining });
  return (
    <li className="flex items-baseline justify-between gap-2">
      <span>{text}</span>
      {limit.resets_at && <span className="shrink-0 text-muted-strong">{t("quotaAlert.resets", { when: formatWhen(limit.resets_at, now, locale) })}</span>}
    </li>
  );
}
