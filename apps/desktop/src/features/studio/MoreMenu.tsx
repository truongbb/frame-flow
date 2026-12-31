import { useId, useRef } from "react";
import { useT, type MessageKey } from "@/i18n";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { useStudio, useStudioContext } from "./StudioContext";
import type { RestartStep } from "./studio-store";
import { useOpenOutput } from "./use-open-output";
import { usePrimaryAction } from "./use-primary-action";
import { useStartPipeline } from "./use-start-pipeline";

const RESTART_STEPS: { step: RestartStep; label: MessageKey; hint: MessageKey; icon: keyof typeof Icons }[] = [
  { step: "translate", label: "studio.menu.restart.translate", hint: "studio.menu.restart.translateHint", icon: "translate" },
  { step: "voice", label: "studio.menu.restart.voice", hint: "studio.menu.restart.voiceHint", icon: "voice" },
  { step: "preview", label: "studio.menu.restart.preview", hint: "studio.menu.restart.previewHint", icon: "start" },
];

/** The ⋯ menu: retry the pipeline from a step over a finished or failed video, the output folder and the timeline. */
export function MoreMenu() {
  const t = useT();
  const reasonId = useId();
  const { studio } = useStudioContext();
  /** The action runs only after the menu has closed: until then the menu holds the focus, and would take it back. */
  const afterClose = useRef<(() => void) | null>(null);
  const openOutput = useOpenOutput();
  const timelineVisible = useStudio((s) => s.ui.timelineVisible);
  const start = useStartPipeline();
  // Offered whenever the video can start and the primary action is something else (review, retry, export, open output).
  const startIsPrimary = usePrimaryAction().action.kind === "start";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild><IconButton icon={Icons.more} label="studio.topbar.more" /></DropdownMenuTrigger>
      <DropdownMenuContent align="end" onCloseAutoFocus={() => { const run = afterClose.current; afterClose.current = null; run?.(); }}>
        <DropdownMenuLabel>{t("studio.menu.restart.title")}</DropdownMenuLabel>
        {RESTART_STEPS.map(({ step, label, hint, icon }) => {
          const Icon = Icons[icon];
          const reason = startIsPrimary ? t("studio.menu.usePrimaryStart") : start.restartReasons(step).map((r) => t(r)).join(" ");
          const id = `${reasonId}-${step}`;
          return (
            <DropdownMenuItem key={step} disabled={start.restartDisabled(step) || startIsPrimary} aria-label={t(label)} aria-describedby={id}
              onSelect={() => { afterClose.current = () => start.restartFrom(step); }}>
              <Icon aria-hidden="true" />
              <span className="flex max-w-64 flex-col">
                {t(label)}
                <span id={id} className="text-xs text-muted">{reason || t(hint)}</span>
              </span>
            </DropdownMenuItem>
          );
        })}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={openOutput}><Icons.folder aria-hidden="true" />{t("studio.menu.openOutput")}</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => studio.getState().setUi({ timelineVisible: !timelineVisible })}>
          <Icons.subtitles aria-hidden="true" />{t(timelineVisible ? "studio.menu.hideTimeline" : "studio.menu.showTimeline")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
