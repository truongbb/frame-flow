import { useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useT } from "@/i18n";

/** The outcome-unknown acknowledgement. Retry stays disabled until the possible charge is acknowledged. */
export function RetryDialog({ open, onConfirm, onClose, pending }: { open: boolean; onConfirm(): void; onClose(): void; pending: boolean }) {
  const t = useT();
  // There is no DialogTrigger, so return focus to whatever opened the dialog.
  const opener = useRef<HTMLElement | null>(null);
  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next && !pending) onClose(); }}>
      <DialogContent
        showCloseButton={false}
        onInteractOutside={(event) => event.preventDefault()}
        onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
        onCloseAutoFocus={(event) => { event.preventDefault(); opener.current?.focus(); }}
      >
        <DialogHeader>
          <DialogTitle>{t("batch.jobs.retry.title")}</DialogTitle>
          <DialogDescription>{t("batch.jobs.retry.intro")}</DialogDescription>
        </DialogHeader>
        <RetryAcknowledgement pending={pending} onConfirm={onConfirm} onClose={onClose} />
      </DialogContent>
    </Dialog>
  );
}

/** Mounted only while the dialog is open, so every opening starts unacknowledged. */
function RetryAcknowledgement({ pending, onConfirm, onClose }: { pending: boolean; onConfirm(): void; onClose(): void }) {
  const t = useT();
  const id = useId();
  const [acknowledged, setAcknowledged] = useState(false);
  return (
    <>
      <div className="flex items-start gap-2">
        <Checkbox id={id} className="mt-0.5" checked={acknowledged} disabled={pending} onCheckedChange={(checked) => setAcknowledged(checked === true)} />
        <label htmlFor={id} className="text-base text-text">{t("batch.jobs.retry.acknowledge")}</label>
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
        <Button
          type="button"
          disabled={!acknowledged || pending}
          aria-busy={pending || undefined}
          onClick={() => { if (acknowledged && !pending) onConfirm(); }}
        >
          {t("batch.jobs.retry.confirm")}
        </Button>
      </DialogFooter>
    </>
  );
}
