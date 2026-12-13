import type { ApiLike } from "@/lib/api/api-like";
import type {
  ActivateExtractionRequest, ActivateExtractionResponse, BatchCreate, BatchCreateResponse, ExtractionConfig, ExtractionConfigPut, SourceDetail, SourcePage,
  StartExtractionRequest, StartExtractionResponse,
} from "@/lib/api/types";
import type { ExtractionFormValue } from "./extraction-form";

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

/** PUT ExtractionConfigPut; expected_revision is null only when the source has no config yet. */
export function saveExtractionConfig(api: ApiLike, projectId: string, sourceId: string, expectedRevision: number | null, v: ExtractionFormValue): Promise<ExtractionConfig> {
  const body: ExtractionConfigPut = { expected_revision: expectedRevision, mode: v.mode, region: v.region, sample_fps: v.sample_fps, ocr_merge_gap_ms: v.ocr_merge_gap_ms, asr_model_id: v.asr_model_id, ocr_model_id: v.ocr_model_id };
  return api.put<ExtractionConfig>(`/sources/${enc(sourceId)}/extraction-config`, body, { projectId });
}
export function startExtraction(api: ApiLike, projectId: string, sourceId: string, configRevision: number, sourceHash: string): Promise<StartExtractionResponse> {
  const body: StartExtractionRequest = { config_revision: configRevision, source_hash: sourceHash };
  return api.post<StartExtractionResponse>(`/sources/${enc(sourceId)}/extract`, body, { projectId });
}
export function activateExtraction(api: ApiLike, projectId: string, sourceId: string, extractionId: string, body: ActivateExtractionRequest): Promise<ActivateExtractionResponse> {
  return api.post<ActivateExtractionResponse>(`/sources/${enc(sourceId)}/extractions/${enc(extractionId)}/activate`, body, { projectId });
}
