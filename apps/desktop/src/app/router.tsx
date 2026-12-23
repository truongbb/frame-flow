import { Component, useEffect, type ReactNode } from "react";
import {
  createHashRouter,
  createMemoryRouter,
  createRoutesFromElements,
  Link,
  Outlet,
  Route,
  useLocation,
  useMatches,
  type RouteObject,
} from "react-router";
import { useT, type T } from "@/i18n";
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
import { StudioRoute } from "@/features/studio/StudioRoute";

/** Static data attached to a route object; `focus` hides the sidebar (focus mode). */
export interface RouteHandle {
  focus?: boolean;
}

const FOCUS: RouteHandle = { focus: true };

/** True when any matched route asks for focus mode. */
export function useFocusMode(): boolean {
  return useMatches().some((m) => (m.handle as RouteHandle | undefined)?.focus === true);
}

function NotBuilt() {
  const t = useT();
  return (
    <div className="page-heading">
      <div>
        <div className="eyebrow">{t("shell.notFound.eyebrow")}</div>
        <h1>{t("shell.notFound.title")}</h1>
        <p>{t("shell.notFound.body")}</p>
      </div>
    </div>
  );
}

/** Project-scoped routes, rendered under `/projects/:projectId`. */
export function projectChildRoutes(): ReactNode {
  return (
    <>
      <Route index element={<LibraryPage />} />
      <Route path="batches/new" element={<BatchIntakePage />} />
      <Route path="batches/:batchId" element={<BatchReviewPage />} />
      <Route path="sources/:sourceId" handle={FOCUS}>
        {/* The studio is the source's index; the old work areas keep their own layout until they are removed. */}
        <Route index element={<StudioRoute />} />
        <Route element={<SourceLayout />}>
          <Route path="setup" element={<VideoSetupRoute />} />
          <Route path="extraction" element={<ExtractionSetupPage />} />
          <Route path="editor" element={<EditorRoute />} />
          <Route path="logs" element={<SourceLogsPage />} />
        </Route>
      </Route>
    </>
  );
}

function LocationReporter({ onChange }: { onChange?(path: string): void }) {
  const location = useLocation();
  useEffect(() => {
    onChange?.(location.pathname + location.search);
  }, [location, onChange]);
  return null;
}

function RouteErrorScreen({ t }: { t: T }) {
  return <section className="empty-state" role="alert"><h2>{t("shell.routeError.title")}</h2><p>{t("shell.routeError.body")}</p><Link className="button primary" to="/">{t("shell.routeError.back")}</Link></section>;
}

/**
 * Catches render errors and errors thrown by cleanups while leaving a screen. It is not re-keyed per route (a keyed
 * boundary unmounts with the screen and lets cleanup errors blank the whole app); it resets when the path changes.
 */
class RouteErrorBoundary extends Component<{ children: ReactNode; resetKey: string; t: T }, { failedAt: string | null }> {
  state: { failedAt: string | null } = { failedAt: null };
  static getDerivedStateFromError() { return { failedAt: "__pending__" }; }
  componentDidCatch() { this.setState({ failedAt: this.props.resetKey }); }
  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.failedAt !== null && this.state.failedAt !== this.props.resetKey) this.setState({ failedAt: null });
  }
  render() {
    if (this.state.failedAt !== null) return <RouteErrorScreen t={this.props.t} />;
    return this.props.children;
  }
}
function RecoverableRoutes({ children }: { children: ReactNode }) {
  const location = useLocation();
  const t = useT();
  return <RouteErrorBoundary resetKey={location.pathname} t={t}>{children}</RouteErrorBoundary>;
}

function RootLayout({ onLocationChange }: { onLocationChange?(path: string): void }) {
  return (
    <>
      <LocationReporter onChange={onLocationChange} />
      <AppShell><Outlet /></AppShell>
    </>
  );
}

/** `createRoutesFromElements` assigns position ids ("0", "0-0") that collide with the outer tree's; drop them. */
function withoutIds(routes: RouteObject[]): RouteObject[] {
  return routes.map((route) => {
    const copy = { ...route };
    delete copy.id;
    if (!copy.index && copy.children) copy.children = withoutIds(copy.children);
    return copy;
  });
}

function appRoutes(onLocationChange?: (path: string) => void): RouteObject[] {
  return [{
    element: <RootLayout onLocationChange={onLocationChange} />,
    children: [
      { path: "diagnostics", element: <DiagnosticsPage /> },
      {
        element: <EngineGate><RecoverableRoutes><Outlet /></RecoverableRoutes></EngineGate>,
        children: [
          { index: true, element: <ProjectsPage /> },
          { path: "projects/:projectId", element: <ProjectRoute><Outlet /></ProjectRoute>, children: withoutIds(createRoutesFromElements(projectChildRoutes())) },
          { path: "presets", element: <PresetsPage /> },
          { path: "presets/:presetId", element: <PresetEditor /> },
          { path: "settings", element: <SettingsPage /> },
          { path: "*", element: <NotBuilt /> },
        ],
      },
    ],
  }];
}

/** The app's data router: hash history in the app, memory history when `memory` is given (tests). */
export function createAppRouter(opts: { memory?: { initialEntries: string[] }; onLocationChange?(path: string): void } = {}) {
  const routes = appRoutes(opts.onLocationChange);
  return opts.memory ? createMemoryRouter(routes, { initialEntries: opts.memory.initialEntries }) : createHashRouter(routes);
}

export type AppDataRouter = ReturnType<typeof createAppRouter>;
