import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { BrandMark } from "@/components/app/BrandMark";
import { IconButton } from "@/components/app/IconButton";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { StatusBadge } from "@/components/app/StatusBadge";
import { ThemeSwitch } from "@/components/app/ThemeSwitch";
import { Button, buttonVariants } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { QuotaAlert } from "@/features/ai/QuotaAlert";
import { AttentionNotifier } from "@/features/jobs/attention-notifier";
import { useSyncStatus } from "@/features/jobs/sync-context";
import type { SyncStatus } from "@/features/jobs/sync-engine";
import { ModelOnboarding } from "@/features/settings/ModelOnboarding";
import { AutoModePill } from "@/features/settings/AutoModePill";
import { UpdateSection } from "@/features/settings/UpdateSection";
import { useAppUpdate } from "@/lib/updates";
import { useT, type MessageKey, type T } from "@/i18n";
import { useConnectionStore } from "@/lib/connection-store";
import { useResource } from "@/lib/use-resource";
import { paths } from "./paths";
import type { SidecarState } from "@/lib/sidecar";
import { ToastViewport } from "@/lib/ui/notifications";
import { BreadcrumbSlot, NavigationSlot } from "@/lib/ui/navigation-slot";
import { cn } from "@/lib/utils";
import { useFocusMode } from "./router";
import { MAX_ENGINE_RESTARTS, RestartEngineButton } from "./SidecarGate";
import { useCurrentProjectName } from "./shell-status";
import { version } from "../../src-tauri/tauri.conf.json";

function engineKey(state: SidecarState): MessageKey {
  switch (state.state) {
    // "ready" only reaches this label while the API client is still being set up.
    case "ready":
    case "starting": return "shell.engine.starting";
    case "incompatible": return "shell.engine.updateNeeded";
    case "shutting_down": return "shell.engine.shuttingDown";
    default: return "shell.engine.unavailable";
  }
}

const SYNC: Record<SyncStatus, [MessageKey, "ok" | "busy" | "bad"]> = {
  live: ["shell.sync.live", "ok"],
  syncing: ["shell.sync.syncing", "busy"],
  connecting: ["shell.sync.connecting", "busy"],
  reconnecting: ["shell.sync.reconnecting", "busy"],
  error: ["shell.sync.error", "bad"],
  stopped: ["shell.sync.stopped", "bad"],
};
const TONE = { ok: "ok", busy: "info", bad: "danger" } as const;
const STATUS_TEXT = { ok: "text-ok", info: "text-info", danger: "text-danger" } as const;

type Group = "projects";
const NAV: ReadonlyArray<{ to: string; icon: LucideIcon; label: MessageKey; group: Group | null }> = [
  { to: "/", icon: Icons.projects, label: "nav.projects", group: "projects" },
  { to: "/presets", icon: Icons.preset, label: "nav.presets", group: null },
  { to: "/voices", icon: Icons.audio, label: "nav.voices", group: null },
  { to: "/watermarks", icon: Icons.watermark, label: "nav.watermarks", group: null },
  { to: "/subtitle-styles", icon: Icons.textStyle, label: "nav.subtitleStyles", group: null },
  { to: "/settings", icon: Icons.settings, label: "nav.settings", group: null },
];
const PROJECT_VIEWS: ReadonlyArray<[string, MessageKey]> = [["recent", "nav.recents"], ["downloading", "nav.downloading"], ["rendering", "nav.rendering"]];

const HOVER = "hover:bg-accent-tint hover:text-accent-strong";
const SUBMENU_LINK = cn("flex h-7 min-w-0 items-center truncate rounded-sm px-2 text-sm text-muted-strong", HOVER, "aria-[current=page]:bg-accent-tint aria-[current=page]:font-medium aria-[current=page]:text-accent-strong");

function versionMismatch(t: T, sidecar: SidecarState): string {
  if (sidecar.state === "unavailable") return sidecar.reason;
  if (sidecar.state === "incompatible") return t("shell.engine.versionMismatch", { expected: sidecar.expected_api_version, actual: sidecar.actual_api_version });
  return "";
}

function EngineFailureMenu({ sidecar }: { sidecar: SidecarState }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton icon={Icons.warning} label={t("shell.engine.failed")} variant="outline" className="text-danger hover:text-danger" />
      </PopoverTrigger>
      <PopoverContent role="region" aria-label={t("shell.engine.recoveryOptions")} align="end" className="flex w-80 flex-col gap-2 text-base">
        <strong className="font-semibold text-text-strong">{t("shell.engine.failed")}</strong>
        <span className="text-sm break-words text-muted-strong">{versionMismatch(t, sidecar)}</span>
        <div className="flex flex-wrap gap-2 pt-1">
          <RestartEngineButton className={buttonVariants({ size: "sm" })} />
          <Button asChild variant="outline" size="sm">
            <Link to="/diagnostics" onClick={() => setOpen(false)}>{t("shell.engine.openDiagnostics")}</Link>
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const t = useT();
  const update = useAppUpdate();
  const initializeUpdates = useAppUpdate((state) => state.initialize);
  useEffect(() => { void initializeUpdates(); }, [initializeUpdates]);
  const focus = useFocusMode();
  const sidecar = useConnectionStore((s) => s.sidecar);
  const projectName = useCurrentProjectName();
  const [syncKey, syncTone] = SYNC[useSyncStatus()];
  const location = useLocation();
  const [openGroups, setOpenGroups] = useState<Record<Group, boolean>>({ projects: true });
  const [sidebar, setSidebar] = useState<"expanded" | "collapsed">(() => {
    try { return localStorage.getItem("frameflow.sidebar") === "collapsed" ? "collapsed" : "expanded"; } catch { return "expanded"; }
  });
  const toggleSidebar = () => {
    const next = sidebar === "expanded" ? "collapsed" : "expanded";
    setSidebar(next);
    try { localStorage.setItem("frameflow.sidebar", next); } catch { /* The layout still changes for this session. */ }
  };
  const hasApi = useConnectionStore((s) => s.api !== null);
  const api = useConnectionStore((s) => s.api);
  const recapCapability = useResource(() => api ? api.get<{ ai_recap_studio?: boolean }>("/capabilities") : Promise.resolve(null), [api]);
  const ready = sidecar.state === "ready" && hasApi;
  const starting = sidecar.state === "starting" || (sidecar.state === "ready" && !hasApi);
  const expanded = sidebar === "expanded";
  const [navigationSlot, setNavigationSlot] = useState<HTMLElement | null>(null);
  const [breadcrumbSlot, setBreadcrumbSlot] = useState<HTMLElement | null>(null);
  const { pathname, search } = location;
  const projectMatch = pathname.match(/^\/projects\/([^/]+)/);
  const projectPath = projectMatch ? `/projects/${projectMatch[1]}` : null;
  const inBatch = pathname.includes("/batches/");
  const inSource = pathname.includes("/sources/");
  const inRecap = pathname.includes("/recap");
  const nested = inBatch || inSource || inRecap;
  // The studio index route shows its own crumbs (portalled by the studio), so the shell adds no area crumb there.
  const studioIndex = /^\/projects\/[^/]+\/sources\/[^/]+\/?$/.test(pathname);
  const area: MessageKey | null = studioIndex ? null : inBatch ? "shell.batch" : inSource ? "shell.video" : null;
  const recoveryAttempts = useConnectionStore((s) => s.recoveryAttempts);
  const restarting = useConnectionStore((s) => s.restarting);
  const reconnecting = sidecar.state === "unavailable" && recoveryAttempts < MAX_ENGINE_RESTARTS;
  const engineFailed = (sidecar.state === "unavailable" && !reconnecting) || sidecar.state === "incompatible";
  const engineText = t(engineKey(sidecar));
  const statusLabel = reconnecting ? t("shell.engine.reconnecting", { attempt: recoveryAttempts + 1, max: MAX_ENGINE_RESTARTS })
    : restarting && recoveryAttempts > 0 ? t("shell.engine.restarting", { attempt: recoveryAttempts, max: MAX_ENGINE_RESTARTS })
    : ready ? t(syncKey) : engineText;
  const statusTone = ready ? TONE[syncTone] : starting || reconnecting ? "info" : "danger";
  const busy = starting || reconnecting;
  const pageLabel = projectPath ? projectName ?? t("shell.project")
    : pathname.startsWith("/settings") ? t("nav.settings")
    : pathname.startsWith("/presets") ? t("nav.presets")
    : pathname.startsWith("/voices") ? t("nav.voices")
    : pathname.startsWith("/watermarks") ? t("nav.watermarks")
    : pathname.startsWith("/subtitle-styles") ? t("nav.subtitleStyles")
    : t("nav.projects");
  const spinner = <span aria-hidden="true" className="size-3 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" />;
  /** `compact` is the collapsed sidebar: a dot or spinner, with the text for screen readers and as the native tooltip. */
  const status = (compact: boolean) => engineFailed ? <EngineFailureMenu sidecar={sidecar} /> : (
    <span role="status" aria-label={t("shell.liveUpdates", { status: statusLabel })} title={statusLabel} className="inline-flex min-w-0">
      {compact
        ? <span className={STATUS_TEXT[statusTone]}>{busy ? spinner : <span aria-hidden="true" className="block size-2 rounded-full bg-current" />}</span>
        : <StatusBadge tone={statusTone}>{busy && spinner}<span className="truncate">{statusLabel}</span></StatusBadge>}
    </span>
  );
  const sidebarLabel = expanded ? t("nav.collapseSidebar") : t("nav.expandSidebar");

  return (
    <div className="flex h-dvh overflow-hidden bg-bg">
      {!focus && (
        <aside data-state={sidebar} className={cn("flex shrink-0 flex-col overflow-hidden border-r border-border bg-surface transition-all duration-200 motion-reduce:transition-none", expanded ? "w-55" : "w-15")}>
          <div className={cn("flex shrink-0 items-center border-b border-border", expanded ? "h-12 gap-2 px-3" : "flex-col gap-1 py-2")}>
            <Link to="/" aria-label={t("nav.home")} className="flex min-w-0 items-center gap-2 rounded-md text-md font-semibold text-text-strong">
              <BrandMark className="h-7" />
              {expanded && <span className="truncate">FrameFlow</span>}
            </Link>
            <IconButton icon={expanded ? Icons.sidebarCollapse : Icons.sidebarExpand} label={sidebarLabel} aria-expanded={expanded}
              onClick={toggleSidebar} className={cn("text-muted-strong", expanded && "ml-auto")} />
          </div>
          <nav aria-label={t("nav.main")} className="relative flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto p-2">
            {NAV.map(({ to, icon: Icon, label, group }) => {
              const text = t(label);
              const open = group !== null && openGroups[group];
              const submenuId = group ? `nav-${group}-submenu` : undefined;
              return (
                <div key={to} className="flex flex-col">
                  <div className="flex items-center gap-1">
                    <NavLink to={to} end={to === "/"} title={expanded ? undefined : text}
                      onClick={() => { if (group) setOpenGroups((current) => ({ ...current, [group]: true })); }}
                      className={({ isActive }) => cn("flex h-8 min-w-0 flex-1 items-center gap-2.5 rounded-md px-2.5 text-base font-medium text-muted-strong", HOVER,
                        isActive && "bg-accent-tint text-accent-strong", !expanded && "justify-center px-0")}>
                      <Icon aria-hidden="true" className="size-4.5 shrink-0" />
                      <span className={expanded ? "truncate" : "sr-only"}>{text}</span>
                    </NavLink>
                    {expanded && group && (
                      <IconButton icon={Icons.expand} size="sm" label={t(open ? "nav.collapseMenu" : "nav.expandMenu", { label: text })}
                        aria-expanded={open} aria-controls={submenuId}
                        className={cn("text-muted [&_svg]:transition-transform motion-reduce:[&_svg]:transition-none", !open && "[&_svg]:-rotate-90")}
                        onClick={() => setOpenGroups((current) => ({ ...current, [group]: !current[group] }))} />
                    )}
                  </div>
                  {expanded && group === "projects" && (
                    <div id={submenuId} hidden={!open} className={cn("mt-0.5 ml-5 flex-col gap-0.5 border-l border-border pl-2", open ? "flex" : "hidden")}>
                      {PROJECT_VIEWS.map(([view, key]) => (
                        <Link key={view} to={`/?view=${view}`} className={SUBMENU_LINK}
                          aria-current={pathname === "/" && search === `?view=${view}` ? "page" : undefined}>{t(key)}</Link>
                      ))}
                      {recapCapability.data?.ai_recap_studio && projectMatch && <Link to={paths.recap(decodeURIComponent(projectMatch[1]))} className={SUBMENU_LINK} aria-current={pathname.includes("/recap") ? "page" : undefined}>{t("recap.title")}</Link>}
                    </div>
                  )}
                </div>
              );
            })}
          </nav>
          <div className={cn("shrink-0 px-3 pb-2", !expanded && "flex justify-center px-1")}><AutoModePill expanded={expanded} /></div>
          {/* The engine and live-update state lives here, not in the top bar; focus mode has no sidebar and keeps it in the header. */}
          <footer className={cn("flex h-10 shrink-0 items-center gap-2 border-t border-border", expanded ? "justify-between px-3" : "justify-center")}>
            {status(!expanded)}
            {expanded && ready && <span className="shrink-0 text-xs text-faint">{t("shell.version", { version })}</span>}
          </footer>
        </aside>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center justify-between gap-4 border-b border-border bg-surface px-5">
          <nav aria-label={t("shell.breadcrumb")} className="group flex min-w-0 items-center gap-2 overflow-hidden text-md text-muted-strong">
            <span ref={setNavigationSlot} className="contents" />
            {projectPath && (
              <Link to={nested ? projectPath : "/"} aria-label={t(nested ? "shell.backToProject" : "shell.backToWorkspace")}
                className={cn("inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-strong group-has-[.breadcrumb-parent]:hidden", HOVER)}>
                <Icons.back aria-hidden="true" className="size-4" />
              </Link>
            )}
            <Link to="/" className="shrink-0 hover:text-accent-strong hover:underline">{t("shell.workspace")}</Link>
            <span aria-hidden="true" className="text-faint">/</span>
            {projectPath && nested
              ? <Link to={projectPath} className="min-w-0 truncate hover:text-accent-strong hover:underline">{projectName ?? t("shell.project")}</Link>
              : <strong aria-current="page" className="min-w-0 truncate font-semibold text-text-strong">{pageLabel}</strong>}
            <span ref={setBreadcrumbSlot} className="contents [&>a]:max-w-48 [&>a]:min-w-0 [&>a]:truncate [&>a]:hover:text-accent-strong [&>a]:hover:underline [&>span]:text-faint" />
            {area && <><span aria-hidden="true" className="text-faint">/</span><strong aria-current="page" className="min-w-0 truncate font-semibold text-text-strong">{t(area)}</strong></>}
          </nav>
          <div className="flex min-w-0 shrink-0 items-center gap-3">
            <QuotaAlert />
            <Popover>
              <PopoverTrigger asChild><IconButton icon={Icons.download} label={t("settings.updates.title")} className={update.info?.version ? "text-accent-strong" : "text-muted-strong"} /></PopoverTrigger>
              <PopoverContent align="end" className="w-112 max-w-full p-0"><UpdateSection /></PopoverContent>
            </Popover>
            <ThemeSwitch variant="icons" />
            {focus && status(false)}
          </div>
        </header>
        <NavigationSlot.Provider value={navigationSlot}>
          <BreadcrumbSlot.Provider value={breadcrumbSlot}>
            {/* `relative`: hidden absolutely positioned inputs must scroll here; otherwise they stretch the whole document. */}
            <main id="main-content" className="relative m-0 w-full max-w-none min-h-0 flex-1 overflow-auto scrollbar-stable px-6 pt-5 pb-6 text-text-body">{children}</main>
          </BreadcrumbSlot.Provider>
        </NavigationSlot.Provider>
      </div>
      <ToastViewport />
      <AttentionNotifier />
      {ready && <ModelOnboarding />}
    </div>
  );
}
