import { create } from "zustand";
import type { SidecarConnection, SidecarState } from "./sidecar";
import type { ApiLike } from "./api/api-like";

export interface ConnectionState {
  sidecar: SidecarState;
  connection: SidecarConnection | null;
  api: ApiLike | null;
  /** +1 whenever base_url or token changes. */
  generation: number;
  setSidecar(s: SidecarState): void;
  setConnection(c: SidecarConnection, api: ApiLike): void;
  reset(): void;
}

export function sameConnection(a: Pick<SidecarConnection, "base_url" | "token"> | null, b: Pick<SidecarConnection, "base_url" | "token">): boolean {
  return a !== null && a.base_url === b.base_url && a.token === b.token;
}

export const useConnectionStore = create<ConnectionState>()((set, get) => ({
  sidecar: { state: "starting" },
  connection: null,
  api: null,
  generation: 0,
  setSidecar: (sidecar) => set({ sidecar }),
  setConnection: (connection, api) => {
    if (sameConnection(get().connection, connection)) { set({ connection }); return; }
    set({ connection, api, generation: get().generation + 1 });
  },
  reset: () => set({ sidecar: { state: "starting" }, connection: null, api: null, generation: 0 }),
}));
