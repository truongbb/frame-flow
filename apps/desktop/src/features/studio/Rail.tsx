import { IconButton } from "@/components/app/IconButton";
import { Toolbar } from "@/components/app/Toolbar";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { STUDIO_PANELS, type StudioPanel } from "@/app/paths";
import { useT, type MessageKey } from "@/i18n";
import { useStudioContext } from "./StudioContext";

const RAIL: Record<StudioPanel, { icon: LucideIcon; label: MessageKey }> = {
  regions: { icon: Icons.region, label: "studio.rail.regions" },
  text: { icon: Icons.textStyle, label: "studio.rail.text" },
  subtitles: { icon: Icons.subtitles, label: "studio.rail.subtitles" },
  audio: { icon: Icons.audio, label: "studio.rail.audio" },
  ai: { icon: Icons.ai, label: "studio.rail.ai" },
  logs: { icon: Icons.logs, label: "studio.rail.logs" },
};

/** The six panel buttons, one per studio panel; shortcuts 1–6 follow the same order. Logs sits at the bottom. */
export function Rail() {
  const t = useT();
  const { panel, setPanel } = useStudioContext();
  return (
    <div className="flex shrink-0 flex-col border-r border-border bg-surface p-1">
      <Toolbar label={t("studio.rail.label")} orientation="vertical">
        {STUDIO_PANELS.map((p, i) => {
          const button = <IconButton key={p} icon={RAIL[p].icon} label={RAIL[p].label} pressed={panel === p} shortcut={String(i + 1)}
            onClick={() => setPanel(p)} />;
          return p === "logs" ? <div key={p} className="mt-auto">{button}</div> : button;
        })}
      </Toolbar>
    </div>
  );
}
