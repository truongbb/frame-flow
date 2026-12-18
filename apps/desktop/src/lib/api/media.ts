import { convertFileSrc, invoke } from "@tauri-apps/api/core";

import { devEngine, devMediaUrl } from "../dev-engine";

export async function requestMediaUrl(projectId: string, artifactId: string): Promise<string> {
  const dev = devEngine();
  if (dev && !("__TAURI_INTERNALS__" in window)) return devMediaUrl(dev, projectId, artifactId);
  const grant = await invoke<{ artifact_id: string; file_path: string; sha256: string }>("request_media_url", { projectId, artifactId });
  return convertFileSrc(grant.file_path);
}
