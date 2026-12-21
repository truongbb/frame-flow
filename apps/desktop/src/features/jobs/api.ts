import type { ApiLike } from "@/lib/api/api-like";
import type { BatchStartResponse, BatchView, JobView, RenderReadyRequest, RenderReadyResponse, RetryRequest } from "@/lib/api/types";

const enc = encodeURIComponent;
// GET/cancel/retry /jobs/*, /batches/*/start and /batches/*/render-ready are owned by M5 and are typed from the M5 plan
// until generated (see lib/api/pending-owner-types.ts). GET /batches/{id} is M2 and generated.
export function getJob(api: ApiLike, projectId: string, jobId: string): Promise<JobView> {
  return api.get<JobView>(`/jobs/${enc(jobId)}`, { projectId });
}
export function cancelJob(api: ApiLike, projectId: string, jobId: string): Promise<JobView> {
  return api.post<JobView>(`/jobs/${enc(jobId)}/cancel`, undefined, { projectId });
}
export function retryJob(api: ApiLike, projectId: string, jobId: string, acknowledgePossibleCharge: boolean): Promise<JobView> {
  const body: RetryRequest = { acknowledge_possible_charge: acknowledgePossibleCharge };
  return api.post<JobView>(`/jobs/${enc(jobId)}/retry`, body, { projectId });
}
export function getBatch(api: ApiLike, projectId: string, batchId: string): Promise<BatchView> {
  return api.get<BatchView>(`/batches/${enc(batchId)}`, { projectId });
}
/** Plan B intake: `downloadOnly` downloads (+ proxies) every video; each one is then set up and started on its own. */
export function startBatch(api: ApiLike, projectId: string, batchId: string, opts?: { downloadOnly?: boolean }): Promise<BatchStartResponse> {
  return api.post<BatchStartResponse>(`/batches/${enc(batchId)}/start`, opts?.downloadOnly ? { download_only: true } : undefined, { projectId });
}
export function renderReady(api: ApiLike, projectId: string, batchId: string, sourceIds: string[] | null = null): Promise<RenderReadyResponse> {
  const body: RenderReadyRequest = { source_ids: sourceIds };
  return api.post<RenderReadyResponse>(`/batches/${enc(batchId)}/render-ready`, body, { projectId });
}
