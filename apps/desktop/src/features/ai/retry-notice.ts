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
    : run.retry_code === "PROVIDER_GATEWAY_UNAVAILABLE" ? "gateway"
    : run.retry_code === "MODEL_INVALID_RESPONSE" ? "invalidResponse"
    : run.retry_code === "MODEL_OUTCOME_UNKNOWN" ? "outcomeUnknown"
    : run.retry_code === "RUN_INTERRUPTED" ? "interrupted" : "connection";
  return t(`studio.ai.run.retry.${key}`, {
    time: at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    attempt: run.retry_attempt,
    limit: run.retry_limit,
  });
}

const STOPPED = new Set(["failed", "waiting_review", "waiting_auth", "waiting_quota"]);

/** How many automatic retries a paused or failed run made before it stopped; null when it made none. */
export function retriesUsedNotice(t: T, run: { state: string; auto_retries_used?: number | null } | null | undefined): string | null {
  if (!run?.auto_retries_used || !STOPPED.has(run.state)) return null;
  return t.plural("studio.ai.run.retriesUsed", run.auto_retries_used);
}
