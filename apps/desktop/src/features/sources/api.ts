import type { ApiLike } from "@/lib/api/api-like";
import type { BatchCreate, BatchCreateResponse, SourceDetail, SourcePage } from "@/lib/api/types";

const enc = encodeURIComponent;
/** GET /projects/{id}/sources?[cursor=…&]limit=50[&batch_id=…]; limit default 50 (owner range 1..200). */
export function listSources(api: ApiLike, projectId: string, opts?: { cursor?: string | null; limit?: number; batchId?: string }): Promise<SourcePage> {
  const q = new URLSearchParams();
  if (opts?.cursor) q.set("cursor", opts.cursor);
  q.set("limit", String(opts?.limit ?? 50));
  if (opts?.batchId) q.set("batch_id", opts.batchId);
  return api.get<SourcePage>(`/projects/${enc(projectId)}/sources?${q.toString()}`, { projectId });
}
export function getSource(api: ApiLike, projectId: string, sourceId: string): Promise<SourceDetail> {
  return api.get<SourceDetail>(`/sources/${enc(sourceId)}`, { projectId });
}

/** POST /projects/{projectId}/batches with the project header. */
export function createBatch(api: ApiLike, projectId: string, body: BatchCreate): Promise<BatchCreateResponse> {
  return api.post<BatchCreateResponse>(`/projects/${enc(projectId)}/batches`, body, { projectId });
}
