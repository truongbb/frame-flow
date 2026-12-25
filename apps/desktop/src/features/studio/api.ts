import type { ApiLike } from "@/lib/api/api-like";

/**
 * The preset a video was set up from. PROVISIONAL until API types are regenerated: hand-written to match the engine
 * contract of `PUT /sources/{source_id}/applied-preset` (404 when the preset no longer exists).
 */
export interface AppliedPreset { preset_id: string; preset_revision: number }

/** Records the preset a video now follows. Does not change the editor revision. */
export function putAppliedPreset(api: ApiLike, projectId: string, sourceId: string, body: AppliedPreset): Promise<AppliedPreset> {
  return api.put<AppliedPreset>(`/sources/${encodeURIComponent(sourceId)}/applied-preset`, body, { projectId });
}
