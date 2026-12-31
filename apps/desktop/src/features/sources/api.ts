import type { ApiLike } from "@/lib/api/api-like";
import type { components } from "@/lib/api/schema";
import type {
  ActivateExtractionRequest, ActivateExtractionResponse, BatchCreate, BatchCreateResponse, ExtractionConfig, ExtractionConfigPut, SourceDetail, SourcePage,
  StartExtractionRequest, StartExtractionResponse, EditorState, SetupPut, SetupResponse, SourceStartRequest, SourceStartResponse,
  StartReadyResponse, VoiceReferenceResponse, BatchPage,
  SourceLogs, SourceWorkflowPut, SourceWorkflowView, SourceSummaryModel,
} from "@/lib/api/types";
import type { ExtractionFormValue } from "./extraction-form";

const enc = encodeURIComponent;
export interface PageQuery { offset: number; limit: number; search?: string; phase?: string | null }
/** GET /projects/{id}/batches with numbered paging; `total` counts the filter. */
export function listBatches(api: ApiLike, projectId: string, opts: PageQuery): Promise<BatchPage> {
  const q = new URLSearchParams({ limit: String(opts.limit), offset: String(opts.offset) });
  if (opts.search?.trim()) q.set("search", opts.search.trim());
  if (opts.phase) q.set("phase", opts.phase);
  return api.get<BatchPage>(`/projects/${enc(projectId)}/batches?${q}`, { projectId });
}
/** GET /projects/{id}/sources; numbered paging with `offset`, or cursor paging when it is omitted. */
export function listSources(api: ApiLike, projectId: string, opts?: { cursor?: string | null; offset?: number; limit?: number; batchId?: string; search?: string }): Promise<SourcePage> {
  const q = new URLSearchParams();
  if (opts?.offset !== undefined) q.set("offset", String(opts.offset));
  else if (opts?.cursor) q.set("cursor", opts.cursor);
  q.set("limit", String(opts?.limit ?? 50));
  if (opts?.batchId) q.set("batch_id", opts.batchId);
  if (opts?.search?.trim()) q.set("search", opts.search.trim());
  return api.get<SourcePage>(`/projects/${enc(projectId)}/sources?${q.toString()}`, { projectId });
}
export function getSource(api: ApiLike, projectId: string, sourceId: string): Promise<SourceDetail> {
  return api.get<SourceDetail>(`/sources/${enc(sourceId)}`, { projectId });
}
export function getSourceLogs(api: ApiLike, projectId: string, sourceId: string): Promise<SourceLogs> {
  return api.get<SourceLogs>(`/sources/${enc(sourceId)}/logs`, { projectId });
}
export function deleteSource(api: ApiLike, projectId: string, sourceId: string): Promise<{ deleted: boolean; cleanup_pending: boolean }> {
  return api.delete<{ deleted: boolean; cleanup_pending: boolean }>(`/sources/${enc(sourceId)}?delete_files=true`, { projectId });
}

/** Replace the card image with a sharp frame from the downloaded video. */
export function regenerateThumbnail(api: ApiLike, projectId: string, sourceId: string): Promise<SourceSummaryModel> {
  return api.post<SourceSummaryModel>(`/sources/${enc(sourceId)}/thumbnail/regenerate`, {}, { projectId });
}

/** POST /projects/{projectId}/batches with the project header. `voice_override` is only valid with `preset_id`: absent =
 *  the preset's voice; `{ voice_id: null }` = no voice; `{ voice_id: "<id>" }` = that library voice. */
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

// --- Plan B per-video setup --------------------------------------------------------------
export function getEditorState(api: ApiLike, projectId: string, sourceId: string): Promise<EditorState> {
  return api.get<EditorState>(`/sources/${enc(sourceId)}/editor`, { projectId });
}
/** PUT /sources/{id}/setup: one CAS save of render spec, OCR region (= subtitle box) and localization. */
export function saveSetup(api: ApiLike, projectId: string, sourceId: string, body: SetupPut): Promise<SetupResponse> {
  return api.put<SetupResponse>(`/sources/${enc(sourceId)}/setup`, body, { projectId });
}
/** 202 → a new chain; 200 with started=false → the chain already running for this source. */
export function startSource(api: ApiLike, projectId: string, sourceId: string, body: SourceStartRequest): Promise<SourceStartResponse> {
  return api.post<SourceStartResponse>(`/sources/${enc(sourceId)}/start`, body, { projectId });
}
/** The note is what the AI reads before it starts. */
export function putSourceWorkflow(api: ApiLike, projectId: string, sourceId: string, body: SourceWorkflowPut): Promise<SourceWorkflowView> {
  return api.put<SourceWorkflowView>(`/sources/${enc(sourceId)}/workflow`, body, { projectId });
}
export type VoiceEngine = components["schemas"]["VoiceEngine"];
/** null makes this video follow the Settings engine; the response carries the engine that applies. */
export function putSourceVoiceEngine(api: ApiLike, projectId: string, sourceId: string, engine: VoiceEngine | null): Promise<components["schemas"]["SourceVoiceEngineView"]> {
  const body: components["schemas"]["SourceVoiceEnginePut"] = { voice_engine: engine };
  return api.put<components["schemas"]["SourceVoiceEngineView"]>(`/sources/${enc(sourceId)}/voice-engine`, body, { projectId });
}
export function startReady(api: ApiLike, projectId: string, batchId: string, ): Promise<StartReadyResponse> {
  return api.post<StartReadyResponse>(`/batches/${enc(batchId)}/start-ready`, undefined, { projectId });
}
export function uploadSourceVoiceReference(api: ApiLike, projectId: string, sourceId: string, expectedEditorRevision: number, file: File, transcript: string): Promise<VoiceReferenceResponse> {
  const form = new FormData();
  form.append("expected_editor_revision", String(expectedEditorRevision));
  form.append("transcript", transcript.trim());
  form.append("file", file);
  return api.postForm<VoiceReferenceResponse>(`/sources/${enc(sourceId)}/voice-reference`, form, { projectId });
}
export function clearSourceVoiceReference(api: ApiLike, projectId: string, sourceId: string, expectedEditorRevision: number): Promise<VoiceReferenceResponse> {
  return api.delete<VoiceReferenceResponse>(`/sources/${enc(sourceId)}/voice-reference?expected_editor_revision=${expectedEditorRevision}`, { projectId });
}
