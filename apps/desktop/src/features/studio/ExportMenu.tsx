import { useId, useRef, type ReactNode } from "react";
import { hasMessage, useT } from "@/i18n";
import { jobStateLabel } from "@/i18n/engine";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { selectDirty } from "./studio-store";
import { useEditorState, useStudioContext } from "./StudioContext";
import { useReviewPreview } from "./use-review-preview";
import { useStudioSelector } from "./use-studio-spec";
import { useVideoBlocked } from "./use-video-blocked";

/** The top bar's Export menu: play the rendered preview, render one, or export the full video. Off until there is a translated subtitle. */
export function ExportMenu() {
  const t = useT();
  const { studio } = useStudioContext();
  const translated = useEditorState((e) => !!e.history?.present.segments.some((s) => s.translated_text?.trim()));
  const dep = useEditorState((e) => e.derivedResources?.preview.dependencies.preview_render);
  const dirty = useStudioSelector(selectDirty);
  const blocked = useVideoBlocked();
  const { available, review, dialog } = useReviewPreview();
  // The dialog opens once the menu has closed and given its focus back (see MoreMenu).
  const afterClose = useRef<(() => void) | null>(null);
  const off = !translated && !available;
  const reason = !translated ? t("studio.export.needsSubtitles") : dirty ? t("studio.primary.blockers.unsaved") : null;
  const stateKey = `studio.stage.previewStates.${dep?.state ?? "none"}`;
  const previewState = t("studio.stage.previewState", { state: hasMessage(stateKey) ? t(stateKey) : dep?.state ?? "" })
    + (dep?.job_state ? ` · ${jobStateLabel(t, dep.job_state)}` : "");
  const disabled = blocked || !translated;

  return <>
    <DropdownMenu>
      <Tooltip>
        <TooltipTrigger asChild>
          <span tabIndex={off ? 0 : undefined} className="inline-flex shrink-0 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
            <DropdownMenuTrigger asChild>
              <Button type="button" variant="outline" disabled={off}><Icons.export aria-hidden="true" />{t("studio.export.menu")}<Icons.expand aria-hidden="true" /></Button>
            </DropdownMenuTrigger>
          </span>
        </TooltipTrigger>
        {off && <TooltipContent>{t("studio.export.needsSubtitles")}</TooltipContent>}
      </Tooltip>
      <DropdownMenuContent align="end" onCloseAutoFocus={() => { const run = afterClose.current; afterClose.current = null; run?.(); }}>
        {available && <>
          <Item icon={Icons.approve} label={t("studio.stage.reviewVideo")} help={previewState} onSelect={() => { afterClose.current = review; }} />
          <DropdownMenuSeparator />
        </>}
        <Item icon={Icons.render} label={t("studio.stage.renderPreview")} help={disabled && reason ? reason : t("studio.export.previewHelp")} disabled={disabled}
          onSelect={() => void studio.getState().renderPreview()} />
        <Item icon={Icons.export} label={t("studio.stage.exportFull")} help={disabled && reason ? reason : t("studio.export.fullHelp")} disabled={disabled}
          onSelect={() => void studio.getState().exportFull()} />
      </DropdownMenuContent>
    </DropdownMenu>
    {dialog}
  </>;
}

function Item({ icon: Icon, label, help, disabled, onSelect }: { icon: LucideIcon; label: string; help: ReactNode; disabled?: boolean; onSelect(): void }) {
  const id = useId();
  return <DropdownMenuItem disabled={disabled} aria-label={label} aria-describedby={id} onSelect={onSelect}>
    <Icon aria-hidden="true" />
    <span className="flex max-w-64 flex-col">{label}<span id={id} className="text-xs text-muted">{help}</span></span>
  </DropdownMenuItem>;
}
