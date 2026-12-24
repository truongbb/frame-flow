import { IconButton } from "@/components/app/IconButton";
import { Toolbar } from "@/components/app/Toolbar";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { STUDIO_PANELS, type StudioPanel } from "@/app/paths";
import { useT, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";
import { useStudio, useStudioContext } from "./StudioContext";
import { useReviewState } from "./use-review-state";

const RAIL: Record<StudioPanel, { icon: LucideIcon; label: MessageKey }> = {
  regions: { icon: Icons.region, label: "studio.rail.regions" },
  text: { icon: Icons.textStyle, label: "studio.rail.text" },
  subtitles: { icon: Icons.subtitles, label: "studio.rail.subtitles" },
  audio: { icon: Icons.audio, label: "studio.rail.audio" },
  ai: { icon: Icons.ai, label: "studio.rail.ai" },
  review: { icon: Icons.approve, label: "studio.rail.review" },
  logs: { icon: Icons.logs, label: "studio.rail.logs" },
};
const ORDER: readonly StudioPanel[] = ["regions", "text", "subtitles", "audio", "ai", "review", "logs"];
/** A coloured, blinking button: something is going on behind it. The colour stays when motion is reduced. */
const SIGNAL = "motion-safe:animate-pulse";

/**
 * One button per studio panel, Logs at the bottom. "Review video" shows once the AI has a result to review.
 * AI blinks while the AI runs; Review video blinks while its result waits for the user.
 */
export function Rail() {
  const t = useT();
  const { panel, setPanel } = useStudioContext();
  const running = useStudio((s) => s.detail?.workflow_status === "ai_running");
  const review = useReviewState();
  const signal = (p: StudioPanel) => p === "ai" && running ? { text: t("studio.rail.aiRunning"), className: `${SIGNAL} bg-accent-solid text-on-accent aria-pressed:bg-accent-solid aria-pressed:text-on-accent` }
    : p === "review" && review === "waiting" ? { text: t("studio.rail.reviewWaiting"), className: panel === "review" ? undefined : `${SIGNAL} bg-ok text-surface` } : null;
  return (
    <div className="flex shrink-0 flex-col border-r border-border bg-surface p-1">
      <Toolbar label={t("studio.rail.label")} orientation="vertical">
        {ORDER.filter((p) => p !== "review" || review !== "none" || panel === "review").map((p) => {
          const active = signal(p);
          return <IconButton key={p} icon={RAIL[p].icon} label={RAIL[p].label} pressed={panel === p} shortcut={String(STUDIO_PANELS.indexOf(p) + 1)}
            tooltip={active?.text} aria-description={active?.text} className={cn(p === "logs" && "mt-auto", active?.className)} onClick={() => setPanel(p)} />;
        })}
      </Toolbar>
    </div>
  );
}
