export const paths = {
  projects: "/" as const,
  project: (id: string) => `/projects/${encodeURIComponent(id)}`,
  newBatch: (projectId: string) => `/projects/${encodeURIComponent(projectId)}/batches/new`,
  batch: (projectId: string, batchId: string) => `/projects/${encodeURIComponent(projectId)}/batches/${encodeURIComponent(batchId)}`,
  setup: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/setup`,
  extraction: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/extraction`,
  editor: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/editor`,
  logs: (projectId: string, sourceId: string) => `/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}/logs`,
  presets: "/presets" as const,
  preset: (id: string) => `/presets/${encodeURIComponent(id)}`,
  settings: "/settings" as const,
  diagnostics: "/diagnostics" as const,
};
