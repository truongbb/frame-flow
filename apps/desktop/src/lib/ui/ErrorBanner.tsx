import { useEffect, useEffectEvent, type ReactNode } from "react";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { hasMessage, useT, type T } from "@/i18n";
import { engineText, errorMessage } from "@/i18n/engine";
import type { ApiError } from "@/lib/api/errors";
import { notify } from "./notifications";
import { attentionLabel } from "@/features/jobs/states";

/** The headline for an error: the translated `errors.<CODE>` when known, else the engine's own text. */
function headlineFor(t: T, error: ApiError, known: boolean): string {
  if (known) return errorMessage(t, error.code, error.message, error.details);
  if (error.message === error.code) return attentionLabel(error.code);
  return error.message ? engineText(t, error.message) : t("common.screens.errorUnknown");
}

/** `toApiError` wraps client-side failures (preconditions, Tauri, network) as status 0 INTERNAL_ERROR; they are not engine errors. */
function isClientError(error: ApiError): boolean {
  return error.code === "INTERNAL_ERROR" && error.status === 0;
}

/**
 * Shows a translated headline for the error code and keeps the engine's own text visible under it
 * (never raw diagnostics). The diagnostic id is copyable text.
 */
export function ErrorBanner({ error, onRetry, onDismiss, children }: { error: ApiError | null | undefined; onRetry?(): void; onDismiss?(): void; children?: ReactNode }) {
  const t = useT();
  const known = error ? !isClientError(error) && hasMessage(`errors.${error.code}`) : false;
  const headline = error ? headlineFor(t, error, known) : null;
  // Engine text that is only the code adds nothing to the translated headline.
  const detail = error && known && error.message && error.message !== headline && error.message !== error.code ? error.message : null;
  // One toast per error (code + engine text): a locale switch re-translates the headline but must not toast again.
  const announce = useEffectEvent(() => { if (headline) notify(headline, "error"); });
  const code = error?.code;
  const message = error?.message;
  useEffect(() => { if (code !== undefined) announce(); }, [code, message]);
  if (!error) return null;
  return (
    <div role="alert" data-slot="error-banner" className="flex flex-wrap items-start gap-3 rounded-lg border border-danger-border bg-danger-bg px-4 py-3 text-base text-text">
      <Icons.error aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="font-medium text-text-strong">{headline}</p>
        {detail && (
          <p data-slot="engine-detail" className="text-sm break-words text-muted">
            <span className="font-medium">{t("common.screens.engineDetail")}: </span>
            <span>{engineText(t, detail)}</span>
          </p>
        )}
        {error.diagnosticId && (
          <p data-slot="diagnostic-id" className="text-sm text-muted">
            {t("common.screens.diagnosticId")}: <code className="font-mono select-all">{error.diagnosticId}</code>
          </p>
        )}
        {children}
      </div>
      {(onRetry || onDismiss) && (
        <div className="flex shrink-0 items-center gap-2">
          {onRetry && <Button type="button" variant="outline" size="sm" onClick={onRetry}>{t("common.retry")}</Button>}
          {onDismiss && <Button type="button" variant="outline" size="sm" onClick={onDismiss}>{t("common.screens.dismiss")}</Button>}
        </div>
      )}
    </div>
  );
}
