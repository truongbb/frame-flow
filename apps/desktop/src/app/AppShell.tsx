import type { ReactNode } from "react";
import { Link, NavLink } from "react-router";
import { Icon, type IconName } from "@/lib/ui/Icon";
import { useConnectionStore } from "@/lib/connection-store";
import type { SidecarState } from "@/lib/sidecar";
import { useCurrentProjectName, useSyncStatusLabel } from "./shell-status";

function engineText(state: SidecarState): string {
  switch (state.state) {
    case "ready": return "Local engine connected";
    case "starting": return "Starting local engine";
    case "incompatible": return "Engine update needed";
    case "shutting_down": return "Engine shutting down";
    default: return "Local engine unavailable";
  }
}

const NAV: [string, IconName, string][] = [["/", "library", "Projects"], ["/presets", "layers", "Presets"], ["/settings", "settings", "Settings"]];

export function AppShell({ children }: { children: ReactNode }) {
  const sidecar = useConnectionStore((s) => s.sidecar);
  const projectName = useCurrentProjectName();
  const sync = useSyncStatusLabel();
  return <div className="app-shell">
    <aside className="sidebar">
      <Link className="brand" to="/" aria-label="FrameFlow home"><span className="brand-mark"><i /><i /><i /></span><span>FrameFlow<span className="brand-meta">LOCAL VIDEO WORKSPACE</span></span></Link>
      <div className="sidebar-label">WORKSPACE</div>
      <nav aria-label="Main navigation">
        {NAV.map(([to, icon, label]) => <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `nav-item ${isActive ? "is-active" : ""}`}><Icon name={icon} />{label}</NavLink>)}
      </nav>
      <div className="sidebar-note"><span className="note-symbol">F</span><strong>A little more room to create.</strong><p>Your projects stay in the folders you choose. Processing runs on this computer.</p></div>
      <footer className="sidebar-footer"><span className={`status-dot ${sidecar.state === "ready" ? "online" : ""}`} /><span>{engineText(sidecar)}</span><span className="version">v0.1</span></footer>
    </aside>
    <div className="main-shell">
      <header className="topbar">
        <div className="breadcrumb">Workspace <span>/</span> <strong>{projectName ?? "FrameFlow"}</strong></div>
        <span className={`sync-badge sync-${sync.tone}`} role="status" aria-label={`Live updates: ${sync.label}`}>{sync.label}</span>
      </header>
      <main id="main-content">{children}</main>
      <footer className="main-footer"><span>FrameFlow <span className="footer-divider">/</span> A focused space for video.</span><span>LOCAL FIRST <span className="footer-dot" /> BUILT WITH CARE</span></footer>
    </div>
  </div>;
}
