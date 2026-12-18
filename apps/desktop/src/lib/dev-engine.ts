/**
 * Development-only browser preview against a locally started engine (no Tauri shell).
 * Enabled when `vite` runs with VITE_FRAMEFLOW_DEV_ENGINE_URL and VITE_FRAMEFLOW_DEV_ENGINE_TOKEN set, e.g.
 *   VITE_FRAMEFLOW_DEV_ENGINE_URL=http://127.0.0.1:8765/ VITE_FRAMEFLOW_DEV_ENGINE_TOKEN=… vite
 * Production builds never read these variables (the branch is removed with `import.meta.env.DEV`).
 */
export interface DevEngine { base_url: string; ws_url: string; token: string }

export function devEngine(): DevEngine | null {
  if (!import.meta.env.DEV) return null;
  const url = import.meta.env.VITE_FRAMEFLOW_DEV_ENGINE_URL as string | undefined;
  const token = import.meta.env.VITE_FRAMEFLOW_DEV_ENGINE_TOKEN as string | undefined;
  if (!url || !token) return null;
  const base = new URL(url);
  return { base_url: `${base.origin}/`, ws_url: `ws://${base.host}/events`, token };
}

/** Resolves an artifact to a file the Vite dev server can serve (`/@fs/…`). */
export async function devMediaUrl(engine: DevEngine, projectId: string, artifactId: string): Promise<string> {
  const response = await fetch(new URL("media-access", engine.base_url), {
    method: "POST",
    headers: { Authorization: `Bearer ${engine.token}`, "X-FrameFlow-Project": projectId, "Content-Type": "application/json" },
    body: JSON.stringify({ artifact_id: artifactId }),
  });
  if (!response.ok) throw new Error(`engine media request returned ${response.status}`);
  const media = await response.json() as { file_path: string };
  return `/@fs${media.file_path}`;
}
