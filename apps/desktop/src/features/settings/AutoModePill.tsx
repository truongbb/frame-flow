import { Link } from "react-router";
import { Icons } from "@/components/app/icons";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAutoMode } from "./use-auto-mode";

export function AutoModePill({ expanded }: { expanded: boolean }) {
  const t = useT();
  const { data, error } = useAutoMode();
  const state = error ? t("settings.autoMode.unavailable") : !data ? t("common.loading") : t(data.settings.enabled ? "settings.autoMode.on" : "settings.autoMode.off");
  const counts = data && !error ? t("settings.autoMode.pillCounts", { running: data.counts.running, queued: data.counts.queued, waiting: data.counts.waiting_quota, attention: data.counts.needs_human, gaveUp: data.counts.gave_up }) : "";
  const label = t("settings.autoMode.pillLabel", { state, counts });
  return <Link to="/settings?section=auto-mode" title={label} aria-label={label}
    className={cn("flex min-h-7 min-w-0 items-center gap-1.5 rounded-full border px-2 text-xs font-medium outline-none focus-visible:ring-2 focus-visible:ring-accent/40", expanded ? "w-full" : "justify-center px-1.5", data?.settings.enabled && !error ? "border-ok-border bg-ok-bg text-ok" : "border-border text-muted-strong hover:bg-accent-tint")}>
    <Icons.autoRun aria-hidden="true" className="size-3.5 shrink-0" />
    {expanded && <><span className="shrink-0">{t("settings.autoMode.pillState", { state })}</span>{counts && <span className="min-w-0 truncate font-normal">{counts}</span>}</>}
  </Link>;
}
