import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

export type SidecarState =
  | { state: "starting" }
  | { state: "ready"; port: number }
  | { state: "unavailable"; reason: string; exit_code: number | null; stderr_tail: string[] }
  | { state: "incompatible"; expected_api_version: number; actual_api_version: number }
  | { state: "shutting_down" };

export interface SidecarConnection { base_url: string; ws_url: string; token: string; state: SidecarState }

export function isDesktop(): boolean { return "__TAURI_INTERNALS__" in window; }
export function getSidecarConnection(): Promise<SidecarConnection> { return invoke("get_sidecar_connection"); }
export function onSidecarState(cb: (state: SidecarState) => void): Promise<() => void> {
  return listen<SidecarState>("sidecar://state", (event) => cb(event.payload));
}
export function restartSidecar(): Promise<SidecarState> { return invoke("restart_sidecar"); }
