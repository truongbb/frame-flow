import type { ApiLike } from "@/lib/api/api-like";
import type { AppliedPreset } from "@/lib/api/types";

export type { AppliedPreset };

/** Records the preset a video now follows (404 when the preset no longer exists). Does not change the editor revision. */
export function putAppliedPreset(api: ApiLike, projectId: string, sourceId: string, body: AppliedPreset): Promise<AppliedPreset> {
  return api.put<AppliedPreset>(`/sources/${encodeURIComponent(sourceId)}/applied-preset`, body, { projectId });
}
