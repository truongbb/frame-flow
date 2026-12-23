/** The studio's panels, in rail order (shortcuts 1–6). */
export type StudioPanel = "regions" | "text" | "subtitles" | "audio" | "ai" | "logs";
export const STUDIO_PANELS: readonly StudioPanel[] = ["regions", "text", "subtitles", "audio", "ai", "logs"];

/** The panel named by `?panel=`, or null when it is missing or unknown. */
export function parsePanel(v: string | null): StudioPanel | null {
  return STUDIO_PANELS.find((p) => p === v) ?? null;
}

export const paths = {
  projects: "/" as const,
  project: (id: string) => `/projects/${encodeURIComponent(id)}`,
  newBatch: (projectId: string) => `/projects/${encodeURIComponent(projectId)}/batches/new`,
  batch: (projectId: string, batchId: string) => `/projects/${encodeURIComponent(projectId)}/batches/${encodeURIComponent(batchId)}`,
  source: (projectId: string, sourceId: string, panel?: StudioPanel) =>
    `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}${panel ? `?panel=${panel}` : ""}`,
  setup: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/setup`,
  extraction: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/extraction`,
  editor: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/editor`,
  logs: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/logs`,
  presets: "/presets" as const,
  preset: (id: string) => `/presets/${encodeURIComponent(id)}`,
  settings: "/settings" as const,
  diagnostics: "/diagnostics" as const,
};
