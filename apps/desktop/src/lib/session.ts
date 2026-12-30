import { ApiClient } from "./api/client";
import type { components } from "./api/schema";
import { getSidecarConnection, isDesktop, onSidecarState, restartSidecar } from "./sidecar";
import type { SidecarConnection, SidecarState } from "./sidecar";
import { open } from "@tauri-apps/plugin-dialog";
import { translate } from "@/i18n";

export type Project = components["schemas"]["ProjectView"];
export type Health = components["schemas"]["HealthResponse"];
export type Capabilities = components["schemas"]["CapabilitiesResponse"];
export interface DesktopBridge {
  isDesktop(): boolean;
  connect(): Promise<SidecarConnection>;
  listen(callback: (state: SidecarState) => void): Promise<() => void>;
  restart(): Promise<SidecarState>;
  chooseDirectory(): Promise<string | null>;
}
export const desktopBridge: DesktopBridge = {
  isDesktop, connect: getSidecarConnection, listen: onSidecarState, restart: restartSidecar,
  async chooseDirectory() { const path = await open({ directory: true, multiple: false, title: translate("common.chooseProjectFolder") }); return typeof path === "string" ? path : null; },
};

export interface ProjectService {
  list(signal?: AbortSignal): Promise<Project[]>;
  get(id: string): Promise<Project>;
  create(value: components["schemas"]["ProjectCreate"]): Promise<Project>;
  health(signal?: AbortSignal): Promise<Health>;
  capabilities(signal?: AbortSignal): Promise<Capabilities>;
}
export function createProjectService(connection: SidecarConnection): ProjectService {
  const api = new ApiClient(connection);
  return {
    list: (signal) => api.get("/projects", { signal }),
    get: (id) => api.get(`/projects/${encodeURIComponent(id)}`),
    create: (value) => api.post("/projects", value),
    health: (signal) => api.get("/health", { signal }),
    capabilities: (signal) => api.get("/capabilities", { signal }),
  };
}
