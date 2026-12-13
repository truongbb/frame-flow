import type { SidecarBridge } from "@/app/providers";
import type { SidecarConnection, SidecarState } from "@/lib/sidecar";

export function createFakeSidecar(initial: SidecarState, conn?: Partial<SidecarConnection>):
  SidecarBridge & { setState(s: SidecarState, conn?: Partial<SidecarConnection>): void; restartCalls: number } {
  let state = initial;
  const port = initial.state === "ready" ? initial.port : 5000;
  let connection: Omit<SidecarConnection, "state"> = { base_url: `http://127.0.0.1:${port}`, ws_url: `ws://127.0.0.1:${port}/events`, token: "tok", ...conn };
  const listeners = new Set<(s: SidecarState) => void>();
  const bridge = {
    restartCalls: 0,
    getConnection: () => Promise.resolve({ ...connection, state }),
    onState: (cb: (s: SidecarState) => void) => { listeners.add(cb); return Promise.resolve(() => { listeners.delete(cb); }); },
    restart: () => { bridge.restartCalls++; return Promise.resolve(state); },
    setState(s: SidecarState, over?: Partial<SidecarConnection>) {
      state = s;
      if (s.state === "ready" && !over?.base_url) connection = { ...connection, base_url: `http://127.0.0.1:${s.port}`, ws_url: `ws://127.0.0.1:${s.port}/events` };
      if (over) connection = { ...connection, ...over };
      for (const l of [...listeners]) l(s);
    },
  };
  return bridge;
}
