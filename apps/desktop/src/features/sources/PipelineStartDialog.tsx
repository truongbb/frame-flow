import { useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useT, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";

export type PipelineUntil = "translated" | "preview_rendered";

const OPTIONS: ReadonlyArray<{ value: PipelineUntil; title: MessageKey; help: MessageKey }> = [
  { value: "translated", title: "batch.pipelineStart.reviewTitle", help: "batch.pipelineStart.reviewHelp" },
  { value: "preview_rendered", title: "batch.pipelineStart.autoTitle", help: "batch.pipelineStart.autoHelp" },
];

/** The selected endpoint is enforced by the engine: review mode never queues TTS. */
export function PipelineStartDialog({ pending = false, onClose, onStart }: {
  pending?: boolean; onClose(): void; onStart(until: PipelineUntil): void;
}) {
  const t = useT();
  // There is no DialogTrigger, so return focus to whatever opened the dialog.
  const opener = useRef<HTMLElement | null>(null);
  const [until, setUntil] = useState<PipelineUntil>("translated");
  const id = useId();
  return (
    <Dialog open onOpenChange={(next) => { if (!next && !pending) onClose(); }}>
      <DialogContent
        showCloseButton={false}
        onInteractOutside={(event) => event.preventDefault()}
        onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
        onCloseAutoFocus={(event) => { event.preventDefault(); opener.current?.focus(); }}
      >
        <DialogHeader>
          <DialogTitle>{t("batch.pipelineStart.title")}</DialogTitle>
          <DialogDescription id={`${id}-legend`}>{t("batch.pipelineStart.legend")}</DialogDescription>
        </DialogHeader>
        <RadioGroup
          aria-labelledby={`${id}-legend`}
          value={until}
          onValueChange={(value) => setUntil(value as PipelineUntil)}
          disabled={pending}
          className="gap-2"
        >
          {OPTIONS.map(({ value, title, help }) => (
            <div
              key={value}
              className={cn(
                "flex items-start gap-3 rounded-lg border p-3",
                until === value ? "border-accent bg-accent-tint" : "border-border",
              )}
            >
              <RadioGroupItem id={`${id}-${value}`} value={value} className="mt-0.5" aria-describedby={`${id}-${value}-help`} />
              <div className="grid gap-1">
                <label htmlFor={`${id}-${value}`} className="text-md font-medium text-text-strong">{t(title)}</label>
                <p id={`${id}-${value}-help`} className="text-sm text-muted">{t(help)}</p>
              </div>
            </div>
          ))}
        </RadioGroup>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="button" disabled={pending} aria-busy={pending || undefined} onClick={() => onStart(until)}>
            {pending ? t("batch.pipelineStart.starting") : t("batch.pipelineStart.start")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
