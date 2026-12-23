import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";

export interface ConfirmLeaveDialogProps {
  open: boolean;
  saving: boolean;
  onSaveAndLeave(): void;
  onDiscard(): void;
  onStay(): void;
  /** `close` words the dialog for closing the window instead of leaving the page. Default `leave`. */
  intent?: "leave" | "close";
  /** Why the last save could not leave; shown under the description while the dialog stays open. */
  error?: string | null;
}

/**
 * Asks what to do with unsaved changes: Stay, Discard, or Save and leave. While `saving`, every
 * choice is disabled and Escape does nothing; otherwise Escape and Stay call `onStay`.
 */
export function ConfirmLeaveDialog({ open, saving, onSaveAndLeave, onDiscard, onStay, intent = "leave", error = null }: ConfirmLeaveDialogProps) {
  const t = useT();
  const closing = intent === "close";
  return (
    <AlertDialog open={open} onOpenChange={(next) => { if (!next && !saving) onStay(); }}>
      <AlertDialogContent data-slot="confirm-leave-dialog" onEscapeKeyDown={(event) => { if (saving) event.preventDefault(); }}>
        <AlertDialogHeader>
          <AlertDialogTitle>{t("common.leave.title")}</AlertDialogTitle>
          <AlertDialogDescription>{t(closing ? "common.leave.closeDescription" : "common.leave.description")}</AlertDialogDescription>
          {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={saving}>{t("common.leave.stay")}</AlertDialogCancel>
          <Button type="button" variant="destructive" disabled={saving} onClick={onDiscard}>
            {t(closing ? "common.leave.discardAndClose" : "common.leave.discard")}
          </Button>
          <Button type="button" disabled={saving} aria-busy={saving || undefined} onClick={onSaveAndLeave}>
            {t(closing ? "common.leave.saveAndClose" : "common.leave.saveAndLeave")}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
