import { useEffect, type ReactNode } from "react";
import { HashRouter, MemoryRouter, Route, Routes, useLocation } from "react-router";
import { AppShell } from "./AppShell";
import { EngineGate, RestartEngineButton } from "./SidecarGate";
import { SettingsPlaceholder } from "./SettingsPlaceholder";
import { ProjectsPage } from "@/features/projects/ProjectsPage";
import { ProjectRoute } from "@/features/projects/ProjectRoute";
import { LibraryPage } from "@/features/sources/LibraryPage";
import { ExtractionSetupPage } from "@/features/sources/ExtractionSetupPage";
import { BatchReviewPage } from "@/features/jobs/BatchReviewPage";
import { BatchIntakePage } from "@/features/sources/BatchIntakePage";
import { PresetsPage } from "@/features/presets/PresetsPage";
import { PresetEditor } from "@/features/presets/PresetEditor";
import { EditorRoute } from "@/features/editor/EditorPage";

export { paths } from "./paths";

function NotBuilt({ title }: { title: string }) {
  return <div className="page-heading"><div><div className="eyebrow">COMING SOON</div><h1>{title}</h1><p>This screen is not available yet.</p></div></div>;
}
/** M7 replaces the element of the editor route with EditorPage. */
export function EditorRoutePlaceholder() {
  return <div className="page-heading"><div><div className="eyebrow">EDITOR</div><h1>Editor</h1><p>Editor is not available yet</p></div></div>;
}
/** Temporary; M8 replaces it. Mounted outside the engine gate, so it never calls useApi. */
function DiagnosticsPlaceholder() {
  return <>
    <div className="page-heading"><div><div className="eyebrow">TROUBLESHOOTING</div><h1>Diagnostics</h1><p>Diagnostic reports will be available in a later version.</p></div></div>
    <section className="settings-section"><h2>Local engine</h2><p className="muted">If the engine stopped, you can restart it here.</p><RestartEngineButton className="button secondary" /></section>
  </>;
}

/** Project-scoped routes, rendered under `/projects/:projectId/*`. */
export function projectChildRoutes(): ReactNode {
  return <>
    <Route index element={<LibraryPage />} />
    <Route path="batches/new" element={<BatchIntakePage />} />
    <Route path="batches/:batchId" element={<BatchReviewPage />} />
    <Route path="sources/:sourceId/extraction" element={<ExtractionSetupPage />} />
    <Route path="sources/:sourceId/editor" element={<EditorRoute />} />
  </>;
}
function ProjectRoutes() {
  return <ProjectRoute><Routes>{projectChildRoutes()}</Routes></ProjectRoute>;
}

function GatedRoutes() {
  return <Routes>
    <Route path="/" element={<ProjectsPage />} />
    <Route path="/projects/:projectId/*" element={<ProjectRoutes />} />
    <Route path="/presets" element={<PresetsPage />} />
    <Route path="/presets/:presetId" element={<PresetEditor />} />
    <Route path="/settings" element={<SettingsPlaceholder />} />
    <Route path="*" element={<NotBuilt title="Page not found" />} />
  </Routes>;
}

function LocationReporter({ onChange }: { onChange?(path: string): void }) {
  const location = useLocation();
  useEffect(() => { onChange?.(location.pathname + location.search); }, [location, onChange]);
  return null;
}

export function AppRouter({ router = "hash", initialEntries, onLocationChange }: { router?: "hash" | "memory"; initialEntries?: string[]; onLocationChange?(path: string): void }) {
  const body = <>
    <LocationReporter onChange={onLocationChange} />
    <AppShell>
      <Routes>
        <Route path="/diagnostics" element={<DiagnosticsPlaceholder />} />
        <Route path="*" element={<EngineGate><GatedRoutes /></EngineGate>} />
      </Routes>
    </AppShell>
  </>;
  return router === "memory" ? <MemoryRouter initialEntries={initialEntries}>{body}</MemoryRouter> : <HashRouter>{body}</HashRouter>;
}
