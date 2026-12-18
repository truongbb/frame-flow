import { Component, useEffect, type ReactNode } from "react";
import {
  HashRouter,
  Link,
  MemoryRouter,
  Route,
  Routes,
  useLocation,
} from "react-router";
import { AppShell } from "./AppShell";
import { EngineGate } from "./SidecarGate";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { ProjectsPage } from "@/features/projects/ProjectsPage";
import { ProjectRoute } from "@/features/projects/ProjectRoute";
import { LibraryPage } from "@/features/sources/LibraryPage";
import { ExtractionSetupPage } from "@/features/sources/ExtractionSetupPage";
import { VideoSetupRoute } from "@/features/sources/VideoSetupPage";
import { SourceLayout } from "@/features/sources/SourceLayout";
import { SourceLogsPage } from "@/features/sources/SourceLogsPage";
import { BatchReviewPage } from "@/features/jobs/BatchReviewPage";
import { BatchIntakePage } from "@/features/sources/BatchIntakePage";
import { PresetsPage } from "@/features/presets/PresetsPage";
import { PresetEditor } from "@/features/presets/PresetEditor";
import { EditorRoute } from "@/features/editor/EditorPage";
import { DiagnosticsPage } from "@/features/diagnostics/DiagnosticsPage";

export { paths } from "./paths";

function NotBuilt({ title }: { title: string }) {
  return (
    <div className="page-heading">
      <div>
        <div className="eyebrow">COMING SOON</div>
        <h1>{title}</h1>
        <p>This screen is not available yet.</p>
      </div>
    </div>
  );
}

/** Project-scoped routes, rendered under `/projects/:projectId/*`. */
export function projectChildRoutes(): ReactNode {
  return (
    <>
      <Route index element={<LibraryPage />} />
      <Route path="batches/new" element={<BatchIntakePage />} />
      <Route path="batches/:batchId" element={<BatchReviewPage />} />
      <Route path="sources/:sourceId" element={<SourceLayout />}>
      <Route path="setup" element={<VideoSetupRoute />} />
      <Route
        path="extraction"
        element={<ExtractionSetupPage />}
      />
      <Route path="editor" element={<EditorRoute />} />
      <Route path="logs" element={<SourceLogsPage />} />
      </Route>
    </>
  );
}
function ProjectRoutes() {
  return (
    <ProjectRoute>
      <Routes>{projectChildRoutes()}</Routes>
    </ProjectRoute>
  );
}

function GatedRoutes() {
  return (
    <Routes>
      <Route path="/" element={<ProjectsPage />} />
      <Route path="/projects/:projectId/*" element={<ProjectRoutes />} />
      <Route path="/presets" element={<PresetsPage />} />
      <Route path="/presets/:presetId" element={<PresetEditor />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="*" element={<NotBuilt title="Page not found" />} />
    </Routes>
  );
}

function LocationReporter({ onChange }: { onChange?(path: string): void }) {
  const location = useLocation();
  useEffect(() => {
    onChange?.(location.pathname + location.search);
  }, [location, onChange]);
  return null;
}

/**
 * Catches render errors and errors thrown by cleanups while leaving a screen. It is not re-keyed per route (a keyed
 * boundary unmounts with the screen and lets cleanup errors blank the whole app); it resets when the path changes.
 */
class RouteErrorBoundary extends Component<{ children: ReactNode; resetKey: string }, { failedAt: string | null }> {
  state: { failedAt: string | null } = { failedAt: null };
  static getDerivedStateFromError() { return { failedAt: "__pending__" }; }
  componentDidCatch() { this.setState({ failedAt: this.props.resetKey }); }
  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.failedAt !== null && this.state.failedAt !== this.props.resetKey) this.setState({ failedAt: null });
  }
  render() {
    if (this.state.failedAt !== null) return <section className="empty-state" role="alert"><h2>This screen could not be displayed</h2><p>Your saved project is still available. Return to Projects and reopen the video.</p><Link className="button primary" to="/">Back to Projects</Link></section>;
    return this.props.children;
  }
}
function RecoverableRoutes({ children }: { children: ReactNode }) {
  const location = useLocation();
  return <RouteErrorBoundary resetKey={location.pathname}>{children}</RouteErrorBoundary>;
}

export function AppRouter({
  router = "hash",
  initialEntries,
  onLocationChange,
}: {
  router?: "hash" | "memory";
  initialEntries?: string[];
  onLocationChange?(path: string): void;
}) {
  const body = (
    <>
      <LocationReporter onChange={onLocationChange} />
      <AppShell>
        <Routes>
          <Route path="/diagnostics" element={<DiagnosticsPage />} />
          <Route
            path="*"
            element={
              <EngineGate>
                <RecoverableRoutes><GatedRoutes /></RecoverableRoutes>
              </EngineGate>
            }
          />
        </Routes>
      </AppShell>
    </>
  );
  return router === "memory" ? (
    <MemoryRouter initialEntries={initialEntries}>{body}</MemoryRouter>
  ) : (
    <HashRouter>{body}</HashRouter>
  );
}
