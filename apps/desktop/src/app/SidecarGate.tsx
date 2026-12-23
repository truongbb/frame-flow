import { useEffect, type ReactNode } from "react";
import { useBridges, type ApiFactory, type SidecarBridge } from "./providers";
import { sameConnection, useConnectionStore } from "@/lib/connection-store";
import type { SidecarState } from "@/lib/sidecar";
import { Button } from "@/components/ui/button";
import { translate, useT } from "@/i18n";
import { cn } from "@/lib/utils";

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

export const MAX_ENGINE_RESTARTS = 5;
export const ENGINE_RETRY_DELAY_MS = 1500;
const STABLE_CONNECTION_MS = 30_000;

/** Owns connection adoption and one bounded recovery loop; screens stay mounted. */
export function SidecarGate({ children }: { children: ReactNode }) {
  const { sidecar, createApi } = useBridges();
  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    let seq = 0;
    let attempts = 0;
    let restarting = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let stableTimer: ReturnType<typeof setTimeout> | undefined;
    const clearRetry = () => { clearTimeout(retryTimer); retryTimer = undefined; };
    const observe = (state: SidecarState) => {
      if (disposed) return;
      if (state.state !== "ready") { clearTimeout(stableTimer); stableTimer = undefined; }
      if (state.state !== "unavailable") clearRetry();
      if (state.state === "ready" && !stableTimer) {
        // A crash loop must not gain a fresh budget just by briefly reporting Ready.
        stableTimer = setTimeout(() => {
          attempts = 0;
          useConnectionStore.setState({ recoveryAttempts: 0 });
          stableTimer = undefined;
        }, STABLE_CONNECTION_MS);
      }
      if (state.state === "unavailable" && !restarting && retryTimer === undefined && attempts < MAX_ENGINE_RESTARTS) {
        retryTimer = setTimeout(() => {
          retryTimer = undefined;
          attempts++;
          restart(false);
        }, ENGINE_RETRY_DELAY_MS);
      }
    };
    const adopt = () => {
      const mine = ++seq;
      void refreshSidecarConnection(sidecar, createApi, () => !disposed && mine === seq).then(() => {
        if (!disposed && mine === seq) observe(useConnectionStore.getState().sidecar);
      }).catch(() => {
        // State events carry native startup errors. Keep a known failure eligible for recovery.
        if (!disposed && mine === seq) observe(useConnectionStore.getState().sidecar);
      });
    };
    const receive = (state: SidecarState) => {
      if (disposed) return;
      ++seq; // Invalidate an older connection read even when the new state is not Ready.
      useConnectionStore.getState().setSidecar(state);
      observe(state);
      if (state.state === "ready") adopt();
    };
    const restart = (manual: boolean) => {
      if (disposed || restarting) return;
      clearRetry();
      if (manual) attempts = 0;
      restarting = true;
      ++seq;
      useConnectionStore.setState({ restarting: true, recoveryAttempts: attempts, sidecar: { state: "starting" } });
      void sidecar.restart().then(receive).catch(() => {
        receive({ state: "unavailable", reason: translate("diagnostics.engine.restartFailed"), exit_code: null, stderr_tail: [] });
      }).finally(() => {
        if (disposed) return;
        restarting = false;
        useConnectionStore.setState({ restarting: false });
        observe(useConnectionStore.getState().sidecar);
      });
    };
    const manualRestart = () => restart(true);
    useConnectionStore.setState({ restartEngine: manualRestart, restarting: false, recoveryAttempts: 0 });
    void sidecar.onState(receive).then((off) => { if (disposed) off(); else unlisten = off; });
    adopt();
    return () => {
      disposed = true;
      clearRetry();
      clearTimeout(stableTimer);
      unlisten?.();
      if (useConnectionStore.getState().restartEngine === manualRestart) useConnectionStore.setState({ restartEngine: null, restarting: false });
    };
  }, [sidecar, createApi]);
  return <>{children}</>;
}

export function RestartEngineButton({ className }: { className?: string }) {
  const t = useT();
  const restart = useConnectionStore((s) => s.restartEngine);
  const restarting = useConnectionStore((s) => s.restarting);
  return <Button type="button" className={cn(className)} disabled={restarting || !restart} onClick={() => restart?.()}>{t("diagnostics.engine.restart")}</Button>;
}

/** Engine failures keep the screen and draft mounted, with data-changing controls disabled. */
export function EngineGate({ children }: { children: ReactNode }) {
  const sidecar = useConnectionStore((s) => s.sidecar);
  const hasApi = useConnectionStore((s) => s.api !== null);
  const ready = sidecar.state === "ready" && hasApi;
  // A page that fills the window (the studio) needs a definite height here; min-h-full alone lets its content stretch it.
  return <fieldset className="m-0 min-h-full min-w-0 border-0 p-0 has-[>[data-fill-height]]:h-full" disabled={!ready} aria-busy={!ready}>{children}</fieldset>;
}
