import { convertFileSrc, invoke } from "@tauri-apps/api/core";

export async function requestMediaUrl(projectId: string, artifactId: string): Promise<string> {
  const grant = await invoke<{ artifact_id: string; file_path: string; sha256: string }>("request_media_url", { projectId, artifactId });
  return convertFileSrc(grant.file_path);
}
