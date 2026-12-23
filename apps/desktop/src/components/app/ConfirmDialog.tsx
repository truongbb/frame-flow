import { useRef, type ReactNode } from "react";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  /** Defaults to `common.cancel`. */
  cancelLabel?: string;
  pending?: boolean;
  /** Styles the confirm button as destructive. Default `true`. */
  destructive?: boolean;
  onConfirm(): void;
  onCancel(): void;
  /** Extra content rendered under the message. */
  children?: ReactNode;
}

/**
 * A controlled confirmation for destructive actions. The confirm button only calls `onConfirm`, so
 * the parent decides when to close. While `pending`, both buttons are disabled and Escape, the
 * overlay and Cancel do nothing; otherwise they call `onCancel`. On close, focus returns to the element
 * that had it when the dialog opened.
 */
export function ConfirmDialog({
  open, title, message, confirmLabel, cancelLabel, pending = false, destructive = true, onConfirm, onCancel, children,
}: ConfirmDialogProps) {
  const t = useT();
  // There is no trigger, so return focus to whatever opened the dialog.
  const opener = useRef<HTMLElement | null>(null);
  return (
    <AlertDialog open={open} onOpenChange={(next) => { if (!next && !pending) onCancel(); }}>
      <AlertDialogContent
        data-slot="confirm-dialog"
        onEscapeKeyDown={(event) => { if (pending) event.preventDefault(); }}
        onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
        onCloseAutoFocus={(event) => { event.preventDefault(); opener.current?.focus(); }}
      >
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{message}</AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={pending}>{cancelLabel ?? t("common.cancel")}</AlertDialogCancel>
          <Button
            type="button"
            variant={destructive ? "destructive" : "default"}
            disabled={pending}
            aria-busy={pending || undefined}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
