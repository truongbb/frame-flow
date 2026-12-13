import { invoke } from "@tauri-apps/api/core";
import type { SidecarState } from "./sidecar";
export interface ModelsDirState {
  path: string;
  is_default: boolean;
}
export function getModelsDir(): Promise<ModelsDirState> {
  return invoke("get_models_dir");
}
export function setModelsDir(path: string | null): Promise<SidecarState> {
  return invoke("set_models_dir", { path });
}
