/** The studio's panels, in shortcut order (1–7). `review` came last, so the older shortcuts keep their numbers. */
export type StudioPanel = "regions" | "text" | "subtitles" | "audio" | "ai" | "logs" | "review";
export const STUDIO_PANELS: readonly StudioPanel[] = ["regions", "text", "subtitles", "audio", "ai", "logs", "review"];

/** The panel named by `?panel=`, or null when it is missing or unknown. */
export function parsePanel(v: string | null): StudioPanel | null {
  return STUDIO_PANELS.find((p) => p === v) ?? null;
}

export const paths = {
  projects: "/" as const,
  recapProjects: "/?workflow=recap" as const,
  project: (id: string) => `/projects/${encodeURIComponent(id)}`,
  newBatch: (projectId: string) => `/projects/${encodeURIComponent(projectId)}/batches/new`,
  batch: (projectId: string, batchId: string) => `/projects/${encodeURIComponent(projectId)}/batches/${encodeURIComponent(batchId)}`,
  source: (projectId: string, sourceId: string, panel?: StudioPanel) =>
    `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}${panel ? `?panel=${panel}` : ""}`,
  setup: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/setup`,
  extraction: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/extraction`,
  editor: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/editor`,
  logs: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/logs`,
  recap: (projectId: string, recapId?: string) => `/projects/${encodeURIComponent(projectId)}/recap${recapId ? `/${encodeURIComponent(recapId)}` : ""}`,
  voices: "/voices" as const,
  watermarks: "/watermarks" as const,
  subtitleStyles: "/subtitle-styles" as const,
  presets: "/presets" as const,
  preset: (id: string) => `/presets/${encodeURIComponent(id)}`,
  settings: "/settings" as const,
  diagnostics: "/diagnostics" as const,
};
