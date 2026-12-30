import type { T } from "@/i18n";

interface RetryFields {
  retry_next_at?: string | null;
  retry_attempt?: number | null;
  retry_limit?: number | null;
  retry_code?: string | null;
}

/** "Retrying at 14:05 (2/5)" for a run waiting out an automatic retry; null when it is not. */
export function retryNotice(t: T, run: RetryFields | null | undefined): string | null {
  if (!run?.retry_next_at || run.retry_attempt == null || run.retry_limit == null) return null;
  const at = new Date(run.retry_next_at);
  if (Number.isNaN(at.getTime())) return null;
  const key = run.retry_code === "PROVIDER_RATE_LIMITED" ? "rateLimit"
    : run.retry_code === "PROVIDER_GATEWAY_UNAVAILABLE" ? "gateway" : "connection";
  return t(`studio.ai.run.retry.${key}`, {
    time: at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    attempt: run.retry_attempt,
    limit: run.retry_limit,
  });
}
