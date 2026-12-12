import { useEffect, type ReactNode } from "react";
import { Link } from "react-router";
import { useBridges, type ApiFactory, type SidecarBridge } from "./providers";
import { sameConnection, useConnectionStore } from "@/lib/connection-store";
import type { SidecarState } from "@/lib/sidecar";

/**
 * Re-reads the sidecar connection. When base_url or token changed, builds a new API client and bumps the generation;
 * the previous client is never used again.
 */
export async function refreshSidecarConnection(sidecar: SidecarBridge, createApi: ApiFactory, isCurrent: () => boolean = () => true): Promise<void> {
  const conn = await sidecar.getConnection();
  if (!isCurrent()) return;
  const store = useConnectionStore.getState();
  store.setSidecar(conn.state);
  if (conn.state.state !== "ready" || !conn.base_url || !conn.token) return;
  if (sameConnection(store.connection, conn) && store.api) store.setConnection(conn, store.api);
  else store.setConnection(conn, createApi(conn));
}

/** Owns the sidecar connection lifecycle. Children stay mounted in every sidecar state; `EngineGate` overlays them. */
export function SidecarGate({ children }: { children: ReactNode }) {
  const { sidecar, createApi } = useBridges();
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    let seq = 0;
    const adopt = () => {
      const mine = ++seq;
      refreshSidecarConnection(sidecar, createApi, () => !disposed && mine === seq).catch(() => {
        // The native command fails while the engine is not ready; the state event stream reports why.
      });
    };
    void sidecar.onState((state) => {
      if (disposed) return;
      useConnectionStore.getState().setSidecar(state);
      if (state.state === "ready") adopt();
    }).then((off) => { if (disposed) off(); else unlisten = off; });
    adopt();
    return () => { disposed = true; unlisten?.(); };
  }, [sidecar, createApi]);
  return <>{children}</>;
}

function overlayCopy(state: SidecarState): { title: string; body?: ReactNode } {
  switch (state.state) {
    case "starting":
    case "ready":
      return { title: "Starting FrameFlow engine…" };
    case "shutting_down":
      return { title: "Shutting down…" };
    case "incompatible":
      return { title: `Engine version mismatch (expected API ${state.expected_api_version}, got ${state.actual_api_version}). Reinstall FrameFlow.` };
    case "unavailable":
      return {
        title: "Engine stopped",
        body: <>
          <p className="gate-reason">{state.reason}</p>
          {state.exit_code !== null && state.exit_code !== undefined && <p className="gate-exit">Exit code {state.exit_code}</p>}
          {state.stderr_tail.length > 0 && <pre className="gate-stderr">{state.stderr_tail.slice(-20).join("\n")}</pre>}
        </>,
      };
  }
}

export function RestartEngineButton({ className = "button primary" }: { className?: string }) {
  const { sidecar, createApi } = useBridges();
  return <button type="button" className={className} onClick={() => {
    void sidecar.restart().then((state) => {
      useConnectionStore.getState().setSidecar(state);
      if (state.state === "ready") return refreshSidecarConnection(sidecar, createApi);
    }).catch(() => undefined);
  }}>Restart engine</button>;
}

/** Covers engine-dependent content with a modal overlay and makes it inert while the engine is not ready. */
export function EngineGate({ children }: { children: ReactNode }) {
  const sidecar = useConnectionStore((s) => s.sidecar);
  const hasApi = useConnectionStore((s) => s.api !== null);
  const ready = sidecar.state === "ready" && hasApi;
  const copy = overlayCopy(sidecar);
  return <>
    <div className="engine-root" inert={!ready}>{hasApi ? children : null}</div>
    {!ready && <div className="gate-backdrop">
      <div className="gate-panel" role="dialog" aria-modal="true" aria-labelledby="gate-title">
        {(sidecar.state === "starting" || sidecar.state === "ready" || sidecar.state === "shutting_down") && <span className="loading-indicator" aria-hidden="true" />}
        <h2 id="gate-title">{copy.title}</h2>
        {copy.body}
        <div className="gate-actions">
          {sidecar.state === "unavailable" && <RestartEngineButton />}
          <Link className="button secondary" to="/diagnostics">Open diagnostics</Link>
        </div>
      </div>
    </div>}
  </>;
}
