import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { Icon, type IconName } from "@/lib/ui/Icon";
import { useConnectionStore } from "@/lib/connection-store";
import { MAX_ENGINE_RESTARTS, RestartEngineButton } from "./SidecarGate";
import type { SidecarState } from "@/lib/sidecar";
import { useCurrentProjectName, useSyncStatusLabel } from "./shell-status";
import { ToastViewport } from "@/lib/ui/notifications";
import { ModelOnboarding } from "@/features/settings/ModelOnboarding";
import { useTheme, type ThemeChoice } from "@/lib/theme";
import "./compact-shell.css";
import "./workspace-settings.css";
import { BreadcrumbSlot, NavigationSlot } from "@/lib/ui/navigation-slot";

function engineText(state: SidecarState): string {
  switch (state.state) {
    case "ready": return "Local engine connected";
    case "starting": return "Starting local engine";
    case "incompatible": return "Engine update needed";
    case "shutting_down": return "Engine shutting down";
    default: return "Local engine unavailable";
  }
}

const THEMES: [ThemeChoice, IconName, string][] = [["system", "monitor", "Match system"], ["light", "sun", "Light"], ["dark", "moon", "Dark"]];
function ThemeSwitch() {
  const choice = useTheme((s) => s.choice);
  const setChoice = useTheme((s) => s.setChoice);
  return <div className="theme-switch" role="radiogroup" aria-label="Appearance">
    {THEMES.map(([value, icon, label]) => <button key={value} type="button" role="radio" aria-checked={choice === value} title={label} aria-label={label}
      className={choice === value ? "is-active" : ""} onClick={() => setChoice(value)}><Icon name={icon} size={15} /></button>)}
  </div>;
}

const NAV: [string, IconName, string][] =[["/", "library", "Projects"], ["/presets", "layers", "Presets"], ["/settings", "settings", "Settings"]];

function EngineFailureMenu({ sidecar }: { sidecar: SidecarState }) {
  const [engineMenuOpen, setEngineMenuOpen] = useState(false);
  const engineMenu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!engineMenuOpen) return;
    const dismiss = (event: PointerEvent) => { if (!engineMenu.current?.contains(event.target as Node)) setEngineMenuOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") { setEngineMenuOpen(false); engineMenu.current?.querySelector("button")?.focus(); } };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", dismiss); document.removeEventListener("keydown", escape); };
  }, [engineMenuOpen]);
  return <div className="engine-status-menu" ref={engineMenu}>
    <button type="button" className="engine-status-button" aria-label="Engine unavailable" aria-expanded={engineMenuOpen} onClick={() => setEngineMenuOpen((v) => !v)} title="Engine unavailable"><Icon name="alert" size={16} /><span className="engine-status-dot" /></button>
    {engineMenuOpen && <div className="engine-status-popover" role="region" aria-label="Engine recovery options">
      <strong>Engine unavailable</strong>
      <span>{sidecar.state === "unavailable" ? sidecar.reason : sidecar.state === "incompatible" ? `Engine version mismatch (expected API ${sidecar.expected_api_version}, got ${sidecar.actual_api_version}). Reinstall FrameFlow.` : ""}</span>
      <div className="engine-status-actions"><RestartEngineButton className="button small primary" /><Link className="button small secondary" to="/diagnostics" onClick={() => setEngineMenuOpen(false)}>Open diagnostics</Link></div>
    </div>}
  </div>;
}

export function AppShell({ children }: { children: ReactNode }) {
  const sidecar = useConnectionStore((s) => s.sidecar);
  const projectName = useCurrentProjectName();
  const sync = useSyncStatusLabel();
  const location = useLocation();
  const [openGroups, setOpenGroups] = useState({ Projects: true, Settings: location.pathname === "/settings" });
  const [sidebar, setSidebar] = useState<"expanded" | "collapsed">(() => {
    try { return localStorage.getItem("frameflow.sidebar") === "collapsed" ? "collapsed" : "expanded"; } catch { return "expanded"; }
  });
  const toggleSidebar = () => {
    const next = sidebar === "expanded" ? "collapsed" : "expanded";
    setSidebar(next);
    try { localStorage.setItem("frameflow.sidebar", next); } catch { /* The layout still changes for this session. */ }
  };
  const hasApi = useConnectionStore((s) => s.api !== null);
  const ready = sidecar.state === "ready" && hasApi;
  const starting = sidecar.state === "starting" || (sidecar.state === "ready" && !hasApi);
  const expanded = sidebar === "expanded";
  const [navigationSlot, setNavigationSlot] = useState<HTMLElement | null>(null);
  const [breadcrumbSlot, setBreadcrumbSlot] = useState<HTMLElement | null>(null);
  const projectMatch = location.pathname.match(/^\/projects\/([^/]+)/);
  const projectPath = projectMatch ? `/projects/${projectMatch[1]}` : null;
  const area = location.pathname.includes("/batches/") ? "Batch" : location.pathname.includes("/sources/") ? "Video" : null;
  const recoveryAttempts = useConnectionStore((s) => s.recoveryAttempts);
  const restarting = useConnectionStore((s) => s.restarting);
  const reconnecting = sidecar.state === "unavailable" && recoveryAttempts < MAX_ENGINE_RESTARTS;
  const engineFailed = (sidecar.state === "unavailable" && !reconnecting) || sidecar.state === "incompatible";
  const statusLabel = reconnecting ? `Reconnecting engine (${recoveryAttempts + 1}/${MAX_ENGINE_RESTARTS})` : restarting && recoveryAttempts > 0 ? `Restarting engine (${recoveryAttempts}/${MAX_ENGINE_RESTARTS})` : ready ? sync.label : engineText(sidecar);
  return <div className={`app-shell sidebar-${sidebar}`}>
    <aside className="sidebar">
      <div className="sidebar-head">
        <Link className="brand" to="/" aria-label="FrameFlow home"><span className="brand-mark"><i /><i /><i /></span><span className="brand-name">FrameFlow</span></Link>
        <button type="button" className="icon-button sidebar-toggle" onClick={toggleSidebar} aria-expanded={expanded}
          aria-label={expanded ? "Collapse sidebar" : "Expand sidebar"} title={expanded ? "Collapse sidebar" : "Expand sidebar"}><Icon name="sidebar" size={18} /></button>
      </div>
      <nav aria-label="Main navigation">
        {NAV.map(([to, icon, label]) => {
          const group = label === "Projects" || label === "Settings" ? label : null;
          const open = group !== null && openGroups[group];
          const submenuId = group ? `nav-${group.toLowerCase()}-submenu` : undefined;
          return <div key={to} className="nav-group">
            <div className="nav-group-heading">
              <NavLink to={to} end={to === "/"} title={label}
                onClick={() => { if (group) setOpenGroups((current) => ({ ...current, [group]: true })); }}
                className={({ isActive }) => `nav-item ${isActive ? "is-active" : ""}`}><Icon name={icon} /><span>{label}</span></NavLink>
              {expanded && group && <button type="button" className="nav-group-toggle"
                aria-label={`${open ? "Collapse" : "Expand"} ${label} menu`} aria-expanded={open} aria-controls={submenuId}
                title={`${open ? "Collapse" : "Expand"} ${label} menu`}
                onClick={() => setOpenGroups((current) => ({ ...current, [group]: !current[group] }))}>
                <Icon name="chevron-down" size={16} />
              </button>}
            </div>
            {expanded && label === "Projects" && <div id={submenuId} className="nav-submenu" hidden={!open}>{[["recent", "Recents"], ["downloading", "Downloading"], ["rendering", "Rendering"]].map(([view, text]) => <Link className={location.pathname === "/" && location.search === `?view=${view}` ? "is-active" : ""} key={view} to={`/?view=${view}`}>{text}</Link>)}</div>}
            {expanded && label === "Settings" && <div id={submenuId} className="nav-submenu" hidden={!open}>{[["providers", "Providers"], ["workflow", "Workflow"], ["ai-connections", "AI Connections"], ["cookies", "Source cookies"], ["tools", "Download tool"], ["models", "Models"], ["pending", "Unknown outcomes"], ["about", "About"]].map(([section, text]) => <Link key={section} to={`/settings?section=${section}`} className={location.pathname === "/settings" && (location.search === `?section=${section}` || (!location.search && section === "providers")) ? "is-active" : ""}>{text}</Link>)}</div>}
          </div>;
        })}
      </nav>
      <footer className="sidebar-footer" title={engineText(sidecar)}><span className={`status-dot ${sidecar.state === "ready" ? "online" : ""}`} /><span className="sidebar-footer-text">{engineText(sidecar)}</span><span className="version">v0.1</span></footer>
    </aside>
    <div className="main-shell">
      <header className="topbar">
        <nav className="breadcrumb" aria-label="Breadcrumb">
          <span ref={setNavigationSlot} />
          {projectPath && <Link className="breadcrumb-back" to={area ? projectPath : "/"} aria-label={area ? "Back to project" : "Back to workspace"}><Icon name="chevron-left" size={16} /></Link>}
          <Link to="/">Workspace</Link>
          <span aria-hidden="true">/</span>
          {projectPath && area ? <Link to={projectPath}>{projectName ?? "Project"}</Link> : <strong aria-current="page">{projectPath ? projectName ?? "Project" : location.pathname.startsWith("/settings") ? "Settings" : location.pathname.startsWith("/presets") ? "Presets" : "Projects"}</strong>}
          <span className="breadcrumb-context" ref={setBreadcrumbSlot} />
          {area && <><span aria-hidden="true">/</span><strong aria-current="page">{area}</strong></>}
        </nav>
        <div className="topbar-actions">
          <ThemeSwitch />
          {engineFailed ? <EngineFailureMenu sidecar={sidecar} /> : <span className={`sync-badge sync-${ready ? sync.tone : starting || reconnecting ? "busy" : "bad"}`} role="status" aria-label={`Live updates: ${statusLabel}`}>{(starting || reconnecting) && <span className="loading-indicator mini" aria-hidden="true" />}{statusLabel}</span>}
        </div>
      </header>
      <NavigationSlot.Provider value={navigationSlot}><BreadcrumbSlot.Provider value={breadcrumbSlot}><main id="main-content">{children}</main></BreadcrumbSlot.Provider></NavigationSlot.Provider>
    </div>
    <ToastViewport />
    {ready && <ModelOnboarding />}
  </div>;
}
