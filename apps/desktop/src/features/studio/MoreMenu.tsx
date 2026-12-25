import { useId, useRef } from "react";
import { useT } from "@/i18n";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { useStudio, useStudioContext } from "./StudioContext";
import { useOpenOutput } from "./use-open-output";
import { usePrimaryAction } from "./use-primary-action";
import { useStartPipeline } from "./use-start-pipeline";

/** The ⋯ menu: a new pipeline over a finished or failed video, the output folder and the timeline. */
export function MoreMenu() {
  const t = useT();
  const reasonId = useId();
  const { studio } = useStudioContext();
  /** A dialog opens only after the menu has closed: until then the menu holds the focus, and would take it back. The
   *  dialog then opens from the ⋯ button, so closing it returns the focus there. */
  const afterClose = useRef<(() => void) | null>(null);
  const openOutput = useOpenOutput();
  const timelineVisible = useStudio((s) => s.ui.timelineVisible);
  const start = useStartPipeline();
  // Offered whenever the video can start and the primary action is something else (review, retry, export, open output).
  const startIsPrimary = usePrimaryAction().action.kind === "start";
  const startReason = startIsPrimary ? t("studio.menu.usePrimaryStart") : start.reasons.map((r) => t(r)).join(" ");

  return <>
    <DropdownMenu>
      <DropdownMenuTrigger asChild><IconButton icon={Icons.more} label="studio.topbar.more" /></DropdownMenuTrigger>
      <DropdownMenuContent align="end" onCloseAutoFocus={() => { const run = afterClose.current; afterClose.current = null; run?.(); }}>
        <DropdownMenuItem disabled={start.disabled || startIsPrimary} aria-label={t("studio.menu.startNew")} aria-describedby={startReason ? reasonId : undefined}
          onSelect={() => { afterClose.current = start.begin; }}>
          <Icons.start aria-hidden="true" />
          <span className="flex max-w-64 flex-col">
            {t("studio.menu.startNew")}
            {startReason && <span id={reasonId} className="text-xs text-muted">{startReason}</span>}
          </span>
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={openOutput}><Icons.folder aria-hidden="true" />{t("studio.menu.openOutput")}</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => studio.getState().setUi({ timelineVisible: !timelineVisible })}>
          <Icons.subtitles aria-hidden="true" />{t(timelineVisible ? "studio.menu.hideTimeline" : "studio.menu.showTimeline")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    {start.dialog}
  </>;
}
