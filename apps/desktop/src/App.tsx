import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { connectEventStream } from "./lib/api/events";
import { isApiError } from "./lib/api/errors";
import { createProjectService, desktopBridge, type Capabilities, type DesktopBridge, type Health, type Project, type ProjectService } from "./lib/session";
import type { SidecarConnection, SidecarState } from "./lib/sidecar";

type View = "projects" | "system" | "settings";
type IconName = "library" | "settings" | "system" | "plus" | "folder" | "arrow" | "search" | "close" | "check" | "refresh";
function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  const paths: Record<IconName, ReactNode> = {
    library: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
    settings: <><path d="m9 3-1 3-3 1-2 5 2 5 3 1 1 3h6l1-3 3-1 2-5-2-5-3-1-1-3Z" /><circle cx="12" cy="12" r="3" /></>,
    system: <><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M8 21h8M12 17v4M7 11h3l2-4 2 7 2-3h2" /></>,
    plus: <path d="M12 5v14M5 12h14" />,
    folder: <path d="M3 7V5a1 1 0 0 1 1-1h5l3 3h8a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z" />,
    arrow: <path d="M5 12h14m-5-5 5 5-5 5" />,
    search: <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 5 5" /></>,
    close: <path d="m6 6 12 12M6 18 18 6" />,
    check: <path d="m5 12 4 4L19 6" />,
    refresh: <><path d="M20 10a8 8 0 1 0-1 7M20 4v6h-6" /></>,
  };
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}
function errorMessage(error: unknown): string { return error instanceof Error ? error.message : "Something went wrong. Please try again."; }
function dateLabel(value: string): string { return new Intl.DateTimeFormat("en", { month: "short", day: "numeric", year: "numeric" }).format(new Date(value)); }

interface AppProps { bridge?: DesktopBridge; serviceFactory?: (connection: SidecarConnection) => ProjectService; eventsEnabled?: boolean }
export default function App({ bridge = desktopBridge, serviceFactory = createProjectService, eventsEnabled = true }: AppProps) {
  const [view, setView] = useState<View>("projects");
  const [state, setState] = useState<SidecarState>({ state: "starting" });
  const [connection, setConnection] = useState<SidecarConnection | null>(null);
  const [service, setService] = useState<ProjectService | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [health, setHealth] = useState<Health | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [eventStatus, setEventStatus] = useState("Connecting");
  const [restart, setRestart] = useState(0);
  const native = bridge.isDesktop();

  useEffect(() => {
    if (!native) return;
    let disposed = false;
    let unlisten: (() => void) | undefined;
    let generation = 0;
    const abort = new AbortController();
    async function connect() {
      const current = ++generation;
      try {
        const next = await bridge.connect();
        if (disposed || current !== generation) return;
        setState(next.state);
        if (next.state.state !== "ready") return;
        const api = serviceFactory(next);
        setConnection(next); setService(api); setLoading(true); setError(null);
        const [items, status, machine] = await Promise.all([api.list(abort.signal), api.health(abort.signal), api.capabilities(abort.signal)]);
        if (!disposed && current === generation) { setProjects(items); setHealth(status); setCapabilities(machine); }
      } catch (failure) { if (!disposed && current === generation) setError(errorMessage(failure)); }
      finally { if (!disposed && current === generation) setLoading(false); }
    }
    void (async () => {
      try {
        unlisten = await bridge.listen((next) => {
          if (disposed) return;
          setState(next);
          if (next.state === "ready") void connect();
          else { generation++; setConnection(null); setService(null); setHealth(null); setCapabilities(null); setShowCreate(false); setLoading(false); }
        });
        if (disposed) { unlisten(); return; }
        await connect();
      } catch (failure) { if (!disposed) { setState({ state: "unavailable", reason: "The desktop engine could not start.", exit_code: null, stderr_tail: [] }); setError(errorMessage(failure)); } }
    })();
    return () => { disposed = true; abort.abort(); unlisten?.(); };
  }, [bridge, native, restart, serviceFactory]);

  useEffect(() => {
    if (!connection || !eventsEnabled) return;
    const stream = connectEventStream(connection, {
      onAuthenticated: () => setEventStatus("Connected"),
      onEvent: () => { /* Durable data remains authoritative. */ },
      onClose: (code) => setEventStatus(code === 4409 ? "Refresh required" : "Disconnected"),
    });
    return () => stream.close();
  }, [connection, eventsEnabled]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "n" && service) { event.preventDefault(); setShowCreate(true); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [service]);

  async function refresh() {
    if (!service) return;
    setLoading(true); setError(null);
    try { const [items, status, machine] = await Promise.all([service.list(), service.health(), service.capabilities()]); setProjects(items); setHealth(status); setCapabilities(machine); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setLoading(false); }
  }
  async function openProject(project: Project) {
    if (!service) return;
    setLoading(true); setError(null);
    try { setActiveProject(await service.get(project.id)); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setLoading(false); }
  }
  const ready = native && state.state === "ready" && service !== null;
  const filteredProjects = projects.filter((p) => `${p.name} ${p.root_path}`.toLocaleLowerCase().includes(query.toLocaleLowerCase())).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const stateText = !native ? "Browser preview" : state.state === "ready" ? "Local engine connected" : state.state === "starting" ? "Starting local engine" : state.state === "incompatible" ? "Engine update needed" : state.state === "shutting_down" ? "Engine shutting down" : "Local engine unavailable";

  return <div className="app-shell">
    <aside className="sidebar">
      <a className="brand" href="#projects" onClick={(event) => { event.preventDefault(); setView("projects"); setActiveProject(null); }} aria-label="FrameFlow home"><span className="brand-mark"><i /><i /><i /></span><span>FrameFlow<span className="brand-meta">LOCAL VIDEO WORKSPACE</span></span></a>
      <div className="sidebar-label">WORKSPACE</div>
      <nav aria-label="Main navigation">
        {([['projects', 'library', 'Projects'], ['system', 'system', 'System status'], ['settings', 'settings', 'Settings']] as const).map(([target, icon, label]) => <button key={target} className={`nav-item ${view === target ? "is-active" : ""}`} aria-current={view === target ? "page" : undefined} onClick={() => { setView(target); setActiveProject(null); }}><Icon name={icon} />{label}{target === "projects" && <span className="nav-count">{projects.length}</span>}</button>)}
      </nav>
      <div className="sidebar-note"><span className="note-symbol">F</span><strong>A little more room to create.</strong><p>Your projects stay in the folders you choose. Processing runs on this computer.</p></div>
      <footer className="sidebar-footer"><span className={`status-dot ${ready ? "online" : ""}`} /><span>{stateText}</span><span className="version">v0.1</span></footer>
    </aside>
    <div className="main-shell">
      <header className="topbar"><div className="breadcrumb">Workspace <span>/</span> <strong>{activeProject ? activeProject.name : view === "projects" ? "Projects" : view === "system" ? "System status" : "Settings"}</strong></div><span className="milestone">LOCAL WORKSPACE</span></header>
      <main id="main-content">
        {!native && <div className="preview-notice"><span className="status-dot" /><span><strong>Design preview</strong> · Open the desktop app to connect to your local engine and create projects.</span></div>}
        {native && state.state !== "ready" && <div className="engine-notice" role="status"><div><strong>{stateText}</strong><p>{state.state === "unavailable" ? state.reason : state.state === "incompatible" ? `Expected API ${state.expected_api_version}; received ${state.actual_api_version}.` : "Your project folders remain on this computer."}</p></div>{state.state !== "starting" && state.state !== "shutting_down" && <button className="button secondary" onClick={() => { setError(null); void bridge.restart().then(setState).then(() => setRestart((n) => n + 1)).catch((failure: unknown) => setError(errorMessage(failure))); }}><Icon name="refresh" size={16} />Restart engine</button>}</div>}
        {error && <div className="error-banner" role="alert"><span>{error}</span><button className="icon-button" aria-label="Dismiss error" onClick={() => setError(null)}><Icon name="close" size={16} /></button></div>}
        {view === "projects" && !activeProject && <>
          <div className="page-heading"><div><div className="eyebrow">YOUR CREATIVE SPACE</div><h1>Projects</h1><p>One place for every video, from first frame to final export.</p></div><button className="button primary" disabled={!ready} onClick={() => setShowCreate(true)}><Icon name="plus" size={18} />New project <kbd>{navigator.platform.includes("Mac") ? "⌘" : "Ctrl"} N</kbd></button></div>
          <section className="welcome-panel" aria-labelledby="welcome-title"><div className="welcome-copy"><span className="small-label">MADE FOR YOUR WORKFLOW</span><h2 id="welcome-title">Start with a place<br />for your next idea.</h2><p>A project keeps your source videos, working files, and outputs together in a folder you own.</p><button className="text-button" disabled={!ready} onClick={() => setShowCreate(true)}>Start a project <Icon name="arrow" size={17} /></button></div><WorkspaceIllustration /></section>
          <div className="library-toolbar"><div className="section-title">Project library <span>{projects.length}</span></div><div className="library-actions"><label className="search-field"><Icon name="search" size={17} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search projects" aria-label="Search projects" /></label><button className="icon-button refresh-button" disabled={!ready || loading} onClick={() => void refresh()} aria-label="Refresh projects"><Icon name="refresh" size={17} /></button></div></div>
          <div className="library" aria-busy={loading}>
            <div className="library-columns"><span>NAME</span><span>LAST UPDATED</span><span>LOCATION</span></div>
            {loading && projects.length === 0 ? <div className="empty-state" role="status"><span className="loading-indicator" /><h3>Opening your library</h3><p>Reading projects from the local engine.</p></div> : filteredProjects.length > 0 ? <ul className="project-list">{filteredProjects.map((project) => <li key={project.id}><button onClick={() => void openProject(project)} disabled={!ready || loading} className="project-row"><span className="project-name"><span className="folder-tile"><Icon name="folder" /></span><strong>{project.name}</strong></span><time dateTime={project.updated_at}>{dateLabel(project.updated_at)}</time><span className="project-path" title={project.root_path}>{project.root_path}</span><Icon name="arrow" size={17} /></button></li>)}</ul> : <div className="empty-state"><span className="empty-folder"><Icon name="folder" size={28} /><span>+</span></span><h3>{query ? "No matching projects" : "Your next project starts here"}</h3><p>{query ? "Try another name or folder path." : "Create a project to give your videos a home."}</p>{!query && <button className="button secondary" disabled={!ready} onClick={() => setShowCreate(true)}><Icon name="plus" size={16} />Create project</button>}</div>}
          </div>
          <div className="library-footnote"><span><Icon name="check" size={14} />Your files, your folders.</span><span>Video tools are not available yet.</span></div>
        </>}
        {view === "projects" && activeProject && <ProjectWorkspace project={activeProject} onBack={() => setActiveProject(null)} />}
        {view === "system" && <SystemView health={health} capabilities={capabilities} stateText={stateText} eventStatus={connection ? eventStatus : "Not connected"} refresh={refresh} ready={ready} loading={loading} />}
        {view === "settings" && <><div className="page-heading"><div><div className="eyebrow">MAKE IT YOURS</div><h1>Settings</h1><p>A quiet workspace, with control over where your work lives.</p></div></div><section className="settings-section"><h2>Workspace</h2><SettingRow title="Project storage" detail="Choose a local folder when you create a project." value="On this computer" /><SettingRow title="Interface language" detail="More languages will be available in a future release." value="English" /><SettingRow title="Motion" detail="The interface follows your operating system’s reduced motion preference." value="System preference" /></section><section className="settings-section"><h2>Providers and models</h2><p className="muted">Translation, voice providers, credentials, and model installation are not available yet. No provider connections are configured.</p><span className="availability-label">COMING SOON</span></section></>}
      </main>
      <footer className="main-footer"><span>FrameFlow <span className="footer-divider">/</span> A focused space for video.</span><span>LOCAL FIRST <span className="footer-dot" /> BUILT WITH CARE</span></footer>
    </div>
    {showCreate && service && <CreateProject bridge={bridge} service={service} onClose={() => setShowCreate(false)} onCreated={(project) => { setProjects((current) => [...current.filter((item) => item.id !== project.id), project]); setActiveProject(project); setShowCreate(false); }} />}
  </div>;
}

function SettingRow({ title, detail, value }: { title: string; detail: string; value: string }) { return <div className="setting-row"><div><h3>{title}</h3><p>{detail}</p></div><span>{value}</span></div>; }
function ProjectWorkspace({ project, onBack }: { project: Project; onBack(): void }) {
  return <><button className="text-button back-button" onClick={onBack}>← All projects</button><div className="page-heading"><div><div className="eyebrow">PROJECT WORKSPACE</div><h1>{project.name}</h1><p className="project-root">{project.root_path}</p></div><span className="availability-label">PROJECT CREATED</span></div><section className="project-foundation"><span className="folder-tile large"><Icon name="folder" size={30} /></span><h2>A home for your next video.</h2><p>Your project is ready. Video import, subtitle extraction, translation, voice, and rendering are not available yet.</p><div className="project-folders">{["sources", "work", "assets", "snapshots", "previews", "outputs"].map((name) => <span key={name}><Icon name="folder" size={15} />{name}/</span>)}</div><div className="foundation-note">No processing jobs have been started.</div></section></>;
}
function SystemView({ health, capabilities, stateText, eventStatus, refresh, ready, loading }: { health: Health | null; capabilities: Capabilities | null; stateText: string; eventStatus: string; refresh(): Promise<void>; ready: boolean; loading: boolean }) {
  return <><div className="page-heading"><div><div className="eyebrow">ON THIS COMPUTER</div><h1>System status</h1><p>Engine connection and capabilities reported by your local installation.</p></div><button className="button secondary" disabled={!ready || loading} onClick={() => void refresh()}><Icon name="refresh" size={17} />Refresh status</button></div><section className="settings-section"><h2>Local engine</h2><SettingRow title="Connection" detail="Authenticated connection to the local engine." value={stateText} /><SettingRow title="Live events" detail="Live updates from the local engine." value={eventStatus} /><SettingRow title="Versions" detail="Application · API · database schema" value={health ? `${health.app_version} · ${health.api_version} · ${health.schema_version}` : "Not connected"} /></section><section className="settings-section"><h2>Processing capabilities</h2><p className="muted">Availability does not imply a successful processing run. Video workflows are not available yet.</p>{([['FFmpeg', health?.ffmpeg_version ?? 'Not detected'], ['yt-dlp', health?.ytdlp_version ?? 'Not installed'], ['Speech recognition', health?.asr.status ?? 'Not checked'], ['Optical character recognition', health?.ocr.status ?? 'Not checked'], ['Audio separation', health?.separation.status ?? 'Not checked'], ['Selected encoder', health?.selected_encoder ?? 'None selected']] as const).map(([title, value]) => <SettingRow key={title} title={title} detail="" value={value} />)}</section><section className="settings-section"><h2>Computer</h2><SettingRow title="Platform" detail="Reported by the local engine." value={capabilities ? `${capabilities.platform} · ${capabilities.architecture}` : "Not connected"} /><SettingRow title="Resources" detail="Logical processors · installed memory" value={capabilities ? `${capabilities.cpu_count} cores · ${(capabilities.ram_bytes / 1024 ** 3).toFixed(1)} GB` : "Not checked"} />{capabilities && (['cuda', 'metal', 'videotoolbox'] as const).map((name) => <SettingRow key={name} title={name === 'videotoolbox' ? 'VideoToolbox' : name === 'cuda' ? 'CUDA' : 'Metal'} detail={capabilities[name].detail ?? ''} value={capabilities[name].status} />)}</section></>;
}
function CreateProject({ bridge, service, onClose, onCreated }: { bridge: DesktopBridge; service: ProjectService; onClose(): void; onCreated(project: Project): void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [rootPath, setRootPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string[]>>({});
  useEffect(() => { const element = dialog.current; element?.showModal(); return () => { element?.close(); }; }, []);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    setBusy(true); setError(null); setFieldErrors({});
    try { const result = await service.create({ name: name.trim(), root_path: rootPath.trim() }); onCreated(result); }
    catch (failure) { setError(errorMessage(failure)); if (isApiError(failure)) setFieldErrors(failure.fieldErrors); setBusy(false); }
  }
  return <dialog ref={dialog} className="create-dialog" onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }} aria-labelledby="create-title"><form onSubmit={(event) => void submit(event)}><div className="dialog-heading"><div><span className="eyebrow">A FRESH START</span><h2 id="create-title">New project</h2></div><button type="button" className="icon-button" disabled={busy} onClick={onClose} aria-label="Close new project"><Icon name="close" /></button></div><p className="dialog-intro">Choose a name and a folder. FrameFlow will organize working files and outputs inside it.</p><label className="form-label" htmlFor="project-name">Project name</label><input id="project-name" className="form-input" autoFocus required maxLength={200} value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Weekend in Hội An" disabled={busy} aria-invalid={!!fieldErrors["body.name"]} aria-describedby={fieldErrors["body.name"] ? "name-error" : undefined} />{fieldErrors["body.name"] && <p className="field-error" id="name-error">{fieldErrors["body.name"].join(" ")}</p>}<label className="form-label" htmlFor="project-folder">Project folder</label><div className="folder-input"><input id="project-folder" className="form-input" required value={rootPath} onChange={(event) => setRootPath(event.target.value)} placeholder="Choose an existing folder" disabled={busy} aria-invalid={!!fieldErrors["body.root_path"]} aria-describedby="folder-help" /><button type="button" className="button secondary" disabled={busy} onClick={() => { void bridge.chooseDirectory().then((path) => { if (path) setRootPath(path); }).catch((failure: unknown) => setError(errorMessage(failure))); }}><Icon name="folder" size={17} />Browse</button></div><p className="field-help" id="folder-help">Use a local, writable folder. Your files stay on this computer.</p>{fieldErrors["body.root_path"] && <p className="field-error">{fieldErrors["body.root_path"].join(" ")}</p>}{error && <p className="form-error" role="alert">{error}</p>}<div className="dialog-actions"><button type="button" className="button secondary" disabled={busy} onClick={onClose}>Cancel</button><button type="submit" className="button primary" disabled={busy || !name.trim() || !rootPath.trim()}>{busy ? "Creating project…" : "Create project"}<Icon name="arrow" size={17} /></button></div></form></dialog>;
}
function WorkspaceIllustration() {
  return <div className="workspace-illustration" aria-hidden="true"><div className="sketch-label">a space for every frame</div><svg viewBox="0 0 430 240" fill="none"><path d="M54 183h324M82 190h271" stroke="#C8CED0" strokeWidth="1.2" /><path d="m79 75 37-17 76 15-7 107-99-4Z" fill="#EAF1EB" stroke="#BECABF" strokeWidth="1.2" /><path d="m79 75 101 13 12-15M180 88l5 92" stroke="#BECABF" strokeWidth="1.2" /><rect x="133" y="49" width="206" height="129" rx="7" fill="#FFF" stroke="#827A91" strokeWidth="1.4" /><path d="M133 66h206" stroke="#DAD6E1" /><circle cx="143" cy="58" r="2" fill="#CBBFDB" /><circle cx="151" cy="58" r="2" fill="#D8D0E4" /><circle cx="159" cy="58" r="2" fill="#E2DDE9" /><rect x="145" y="78" width="113" height="66" rx="2" fill="#F0EDF5" /><path d="m146 131 29-29 25 22 19-15 39 26v9H146Z" fill="#D6CFE3" /><circle cx="232" cy="94" r="7" fill="#DFE8DE" /><path d="M271 83h54M271 91h42M271 109h54M271 117h35M271 135h46" stroke="#D4CFDD" strokeWidth="3" /><rect x="145" y="154" width="180" height="12" rx="2" fill="#F5F3F8" /><path d="M151 158v4m4-5v6m4-4v2m4-4v6m4-5v4m4-6v8m4-6v4m4-5v6m4-4v2m4-5v8m4-6v4m4-5v6m4-4v2m4-5v8m4-6v4m4-5v6m4-4v2m4-4v6m4-5v4m4-6v8" stroke="#B5A6CB" strokeWidth="1.4" /><path d="M211 178v11h46v-11M198 190h72" stroke="#827A91" strokeWidth="1.4" /><path d="m318 159 32-10 20 20-32 10Z" fill="#ECE7F3" stroke="#B5A6CB" /><path d="m338 179 32-10v17l-32 10-20-20v-17m20 20v17" stroke="#B5A6CB" /><path d="m320 68 4-13m5 15 10-9M116 113l-8-5m13-4-2-8" stroke="#A6B3A6" strokeWidth="1.4" strokeLinecap="round" /></svg><div className="sketch-caption"><span />IDEAS IN. POSSIBILITIES OUT.</div></div>;
}
