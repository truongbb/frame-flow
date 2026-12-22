import { createContext, useContext, useMemo, type ReactNode } from "react";
import { ApiClient } from "@/lib/api/client";
import { connectEventStream } from "@/lib/api/events";
import type { ApiLike } from "@/lib/api/api-like";
import { getSidecarConnection, isDesktop, onSidecarState, restartSidecar, type SidecarConnection, type SidecarState } from "@/lib/sidecar";
import { defaultNative } from "@/lib/native";
import { SyncProvider } from "@/features/jobs/sync-context";
import { devEngine } from "@/lib/dev-engine";
import { LocaleProvider, type Locale } from "@/i18n";

export type { ApiLike } from "@/lib/api/api-like";

export interface SidecarBridge {
  getConnection(): Promise<SidecarConnection>;
  onState(cb: (s: SidecarState) => void): Promise<() => void>;
  restart(): Promise<SidecarState>;
}
export type ApiFactory = (conn: Pick<SidecarConnection, "base_url" | "token">) => ApiLike;
export type EventConnector = typeof connectEventStream;
export interface NativeBridge {
  pickDirectory(): Promise<string | null>;
  pickVideoFiles(): Promise<string[]>;
  revealInFolder(projectId: string, relPath: string): Promise<void>;
  requestMediaUrl(projectId: string, artifactId: string): Promise<string>;
  /** Registers a window close-requested listener; call `event.preventDefault()` to keep the window open. Resolves to the unlisten function. */
  onCloseRequested(handler: (event: { preventDefault(): void }) => void | Promise<void>): Promise<() => void>;
  /** Closes the window without emitting a close-requested event. */
  destroyWindow(): Promise<void>;
}
export interface AppProvidersProps {
  sidecar?: SidecarBridge; createApi?: ApiFactory; connectEvents?: EventConnector; native?: NativeBridge;
  pollIntervalMs?: number; locale?: Locale; children: ReactNode;
}
export interface Bridges {
  sidecar: SidecarBridge; createApi: ApiFactory; connectEvents: EventConnector; native: NativeBridge; pollIntervalMs: number;
}

const BROWSER_PREVIEW: SidecarState = {
  state: "unavailable", reason: "Browser preview: open the FrameFlow desktop app to connect to the local engine.", exit_code: null, stderr_tail: [],
};
/** Backed by M1 `sidecar.ts`. Outside the desktop shell it reports an honest "unavailable" state instead of invoking Tauri. */
const DEV_ENGINE = devEngine();
export const defaultSidecar: SidecarBridge = {
  getConnection: () => (isDesktop() ? getSidecarConnection()
    : DEV_ENGINE ? Promise.resolve({ ...DEV_ENGINE, state: { state: "ready", port: Number(new URL(DEV_ENGINE.base_url).port) } })
      : Promise.resolve({ base_url: "", ws_url: "", token: "", state: BROWSER_PREVIEW })),
  onState: (cb) => (isDesktop() ? onSidecarState(cb) : Promise.resolve(() => undefined)),
  restart: () => (isDesktop() ? restartSidecar() : Promise.resolve(BROWSER_PREVIEW)),
};
export const defaultCreateApi: ApiFactory = (conn) => new ApiClient(conn);

const BridgeContext = createContext<Bridges | null>(null);

export function BridgeProvider({ sidecar = defaultSidecar, createApi = defaultCreateApi, connectEvents = connectEventStream, native = defaultNative, pollIntervalMs = 15_000, children }: AppProvidersProps) {
  const value = useMemo<Bridges>(() => ({ sidecar, createApi, connectEvents, native, pollIntervalMs }), [sidecar, createApi, connectEvents, native, pollIntervalMs]);
  return <BridgeContext.Provider value={value}>{children}</BridgeContext.Provider>;
}
export function AppProviders(props: AppProvidersProps) {
  return <LocaleProvider initialLocale={props.locale}><BridgeProvider {...props}><SyncProvider>{props.children}</SyncProvider></BridgeProvider></LocaleProvider>;
}
export function useBridges(): Bridges {
  const value = useContext(BridgeContext);
  if (!value) throw new Error("AppProviders is missing.");
  return value;
}
export function useNative(): NativeBridge { return useBridges().native; }
