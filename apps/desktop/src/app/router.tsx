import { Component, lazy, Suspense, useEffect, useState, type ComponentType, type ReactNode } from "react";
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
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { AppShell } from "./AppShell";
import { EngineGate } from "./SidecarGate";
import { ProjectsPage } from "@/features/projects/ProjectsPage";
import { ProjectRoute } from "@/features/projects/ProjectRoute";
import { LibraryPage } from "@/features/sources/LibraryPage";
import { DiagnosticsPage } from "@/features/diagnostics/DiagnosticsPage";

// The first screens are in the main file; the others are read when they are opened, so the app starts with less to load.
const loaders: (() => Promise<unknown>)[] = [];
function page<P extends object>(load: () => Promise<ComponentType<P>>) {
  let ready: ComponentType<P> | null = null;
  const read = async () => ({ default: (ready ??= await load()) });
  loaders.push(read);
  const Loading = lazy(read) as unknown as ComponentType<P>;
  // A page that is already read shows at once, without passing through the loading state.
  return function LazyPage(props: P) {
    const [View] = useState<ComponentType<P>>(() => ready ?? Loading);
    return <View {...props} />;
  };
}
const StudioRoute = page(async () => (await import("@/features/studio/StudioRoute")).StudioRoute);
const LegacySourceRedirect = page(async () => (await import("@/features/studio/StudioRoute")).LegacySourceRedirect);
const BatchIntakePage = page(async () => (await import("@/features/sources/BatchIntakePage")).BatchIntakePage);
const BatchReviewPage = page(async () => (await import("@/features/jobs/BatchReviewPage")).BatchReviewPage);
const PresetsPage = page(async () => (await import("@/features/presets/PresetsPage")).PresetsPage);
const PresetEditor = page(async () => (await import("@/features/presets/PresetEditor")).PresetEditor);
const VoicesPage = page(async () => (await import("@/features/voices/VoicesPage")).VoicesPage);
const WatermarkLibraryPage = page(async () => (await import("@/features/watermark-library/WatermarkLibraryPage")).WatermarkLibraryPage);
const SubtitleStyleLibraryPage = page(async () => (await import("@/features/subtitle-style-library/SubtitleStyleLibraryPage")).SubtitleStyleLibraryPage);
const SettingsPage = page(async () => (await import("@/features/settings/SettingsPage")).SettingsPage);
const RecapRoute = page(async () => (await import("@/features/recap/RecapRoute")).RecapRoute);
const RecapLanding = page(async () => (await import("@/features/recap/RecapLanding")).RecapLanding);

/** Reads the other screens once the first one is up, so opening them later is immediate. A failure is reported when the screen opens. */
export async function preloadPages(): Promise<void> {
  for (const load of loaders) await load().catch(() => undefined);
}

/** Static data attached to a route object; `focus` hides the sidebar (focus mode). */
export interface RouteHandle {
  focus?: boolean;
}

const FOCUS: RouteHandle = { focus: true };

/** True when any matched route asks for focus mode. */
export function useFocusMode(): boolean {
  return useMatches().some((m) => (m.handle as RouteHandle | undefined)?.focus === true);
}

function PageLoading() {
  const t = useT();
  return <LoadingState label={t("common.loading")} />;
}

function NotBuilt() {
  const t = useT();
  return (
    <div className="flex flex-col gap-1">
      <p className="text-sm text-muted">{t("shell.notFound.eyebrow")}</p>
      <h1 className="text-xl font-semibold text-text-strong">{t("shell.notFound.title")}</h1>
      <p className="text-base text-muted">{t("shell.notFound.body")}</p>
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
      <Route path="recap" element={<RecapLanding />} />
      <Route path="recap/:recapId" element={<RecapRoute />} handle={FOCUS} />
      <Route path="sources/:sourceId" handle={FOCUS}>
        <Route index element={<StudioRoute />} />
        {/* The old pages' addresses, which source cards still link to. */}
        <Route path="setup" element={<LegacySourceRedirect panel="regions" />} />
        <Route path="extraction" element={<LegacySourceRedirect panel="subtitles" />} />
        <Route path="editor" element={<LegacySourceRedirect panel="subtitles" />} />
        <Route path="logs" element={<LegacySourceRedirect panel="logs" />} />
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
  return <section role="alert">
    <EmptyState icon={Icons.warning} title={t("shell.routeError.title")} description={t("shell.routeError.body")}
      action={<Button asChild><Link to="/">{t("shell.routeError.back")}</Link></Button>} />
  </section>;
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
        element: <EngineGate><RecoverableRoutes><Suspense fallback={<PageLoading />}><Outlet /></Suspense></RecoverableRoutes></EngineGate>,
        children: [
          { index: true, element: <ProjectsPage /> },
          { path: "projects/:projectId", element: <ProjectRoute><Outlet /></ProjectRoute>, children: withoutIds(createRoutesFromElements(projectChildRoutes())) },
          { path: "presets", element: <PresetsPage /> },
          { path: "presets/:presetId", element: <PresetEditor /> },
          { path: "voices", element: <VoicesPage /> },
          { path: "watermarks", element: <WatermarkLibraryPage /> },
          { path: "subtitle-styles", element: <SubtitleStyleLibraryPage /> },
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
