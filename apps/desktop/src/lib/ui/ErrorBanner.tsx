import { useEffect, type ReactNode } from "react";
import type { ApiError } from "@/lib/api/errors";
import { notify } from "./notifications";
import { attentionLabel } from "@/features/jobs/states";

/** Shows ErrorEnvelope.message and field-free context; never raw diagnostics. The diagnostic id is copyable text. */
export function ErrorBanner({ error, onRetry, onDismiss, children }: { error: ApiError | null | undefined; onRetry?(): void; onDismiss?(): void; children?: ReactNode }) {
  const message = error ? (error.message === error.code ? attentionLabel(error.code) : error.message) : null;
  useEffect(() => { if (message) notify(message, "error"); }, [message]);
  if (!error) return null;
  return <div className="error-banner" role="alert">
    <div className="error-copy">
      <span>{message}</span>
      {error.diagnosticId && <span className="diagnostic-id">Diagnostic ID: <code>{error.diagnosticId}</code></span>}
      {children}
    </div>
    <div className="error-actions">
      {onRetry && <button type="button" className="button secondary" onClick={onRetry}>Try again</button>}
      {onDismiss && <button type="button" className="button secondary" onClick={onDismiss}>Dismiss</button>}
    </div>
  </div>;
}
