import { useEffect, useRef, type ReactNode } from "react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { useT } from "@/i18n";
import { engineText, errorMessage } from "@/i18n/engine";
import type { ApiError } from "@/lib/api/errors";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  /** Defaults to `common.cancel`. */
  cancelLabel?: string;
  pending?: boolean;
  /** The confirm button's label while `pending`. Defaults to `confirmLabel`. */
  pendingLabel?: string;
  /** The progress row shown in the body while `pending`. Defaults to `pendingLabel`. */
  pendingText?: string;
  /**
   * Lets a pending action keep running with the dialog closed. When set, the footer swaps Cancel for a
   * "Run in background" button, and Escape and the overlay do the same while `pending`.
   */
  onBackground?(): void;
  /** Defaults to `common.confirm.runInBackground`. */
  backgroundLabel?: string;
  /** Helper text next to the background button. Defaults to `common.confirm.backgroundHint`. */
  backgroundHint?: string;
  /** A failed action. Shown as a danger alert; it only appears while the action is not `pending`. */
  error?: ApiError | null;
  /** Defaults to `common.confirm.errorTitle`. */
  errorTitle?: string;
  /** Guidance or a link rendered inside the error alert. */
  errorAction?: ReactNode;
  /** Styles the confirm button as destructive. Default `true`. */
  destructive?: boolean;
  onConfirm(): void;
  onCancel(): void;
  /** Extra content rendered under the message. */
  children?: ReactNode;
}

/**
 * A controlled confirmation for destructive actions. The confirm button only calls `onConfirm`, so
 * the parent decides when to close. While `pending`, the confirm button shows a spinner and is disabled.
 * Without `onBackground` Cancel is disabled and Escape and the overlay do nothing; with it, Cancel becomes
 * "Run in background" and Escape and the overlay call `onBackground`. Otherwise they call `onCancel`. A failed
 * action (`error`) is shown inside the dialog and the buttons return to normal so the user can retry.
 * On close, focus returns to the element that had it when the dialog opened.
 */
export function ConfirmDialog({
  open, title, message, confirmLabel, cancelLabel, pending = false, pendingLabel, pendingText, onBackground, backgroundLabel, backgroundHint,
  error = null, errorTitle, errorAction, destructive = true, onConfirm, onCancel, children,
}: ConfirmDialogProps) {
  const t = useT();
  // There is no trigger, so return focus to whatever opened the dialog.
  const opener = useRef<HTMLElement | null>(null);
  const backgroundButton = useRef<HTMLButtonElement | null>(null);
  const background = pending && !!onBackground;
  // The confirm button that had focus is now disabled and Cancel is gone; keep focus inside the footer.
  useEffect(() => { if (background) backgroundButton.current?.focus(); }, [background]);
  const busyLabel = pendingLabel ?? confirmLabel;
  const errorText = error ? (error.message && error.message !== error.code ? engineText(t, error.message) : errorMessage(t, error.code, error.message, error.details)) : null;
  return (
    <AlertDialog open={open} onOpenChange={(next) => { if (next) return; if (!pending) onCancel(); else if (onBackground) onBackground(); }}>
      <AlertDialogContent
        data-slot="confirm-dialog"
        onEscapeKeyDown={(event) => { if (pending && !onBackground) event.preventDefault(); }}
        onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
        onCloseAutoFocus={(event) => { event.preventDefault(); opener.current?.focus(); }}
      >
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{message}</AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        {pending && (
          <div role="status" data-slot="confirm-progress" className="flex items-center gap-2.5 rounded-lg border border-border bg-surface-2 px-3.5 py-3 text-sm text-text">
            <span aria-hidden="true" className="size-4 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent text-muted motion-reduce:animate-none" />
            <span>{pendingText ?? busyLabel}</span>
          </div>
        )}
        {!pending && error && (
          <div role="alert" data-slot="confirm-error" className="flex items-start gap-3 rounded-lg border border-danger-border bg-danger-bg px-4 py-3 text-base text-text">
            <Icons.error aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <p className="font-medium text-text-strong">{errorTitle ?? t("common.confirm.errorTitle")}</p>
              {errorText && <p className="text-sm break-words text-muted">{errorText}</p>}
              {error.diagnosticId && (
                <p className="text-sm text-muted">{t("common.screens.diagnosticId")}: <code className="font-mono select-all">{error.diagnosticId}</code></p>
              )}
              {errorAction}
            </div>
          </div>
        )}
        <AlertDialogFooter>
          {background ? <>
            <p data-slot="confirm-background-hint" className="text-sm text-muted sm:mr-auto sm:max-w-3xs sm:self-center">
              {backgroundHint ?? t("common.confirm.backgroundHint")}
            </p>
            <Button ref={backgroundButton} type="button" variant="outline" onClick={onBackground}>
              <Icons.background aria-hidden="true" />{backgroundLabel ?? t("common.confirm.runInBackground")}
            </Button>
          </> : <AlertDialogCancel disabled={pending}>{cancelLabel ?? t("common.cancel")}</AlertDialogCancel>}
          <Button
            type="button"
            variant={destructive ? "destructive" : "default"}
            disabled={pending}
            aria-busy={pending || undefined}
            onClick={onConfirm}
          >
            {pending && <span aria-hidden="true" className="size-3.5 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" />}
            {pending ? busyLabel : confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
