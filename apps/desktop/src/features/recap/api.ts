import type { ApiLike } from "@/lib/api/api-like";
import type { RecapJob, RecapNarration, RecapProject, RecapScript, RecapTimeline, RecapVoice, RecapItem, MixSettings } from "./types";

const enc = encodeURIComponent;
const recapPath = (projectId: string, recapId: string) => `/projects/${enc(projectId)}/recap/${enc(recapId)}`;
const itemPath = (projectId: string, recapId: string, itemId: string) => `${recapPath(projectId, recapId)}/items/${enc(itemId)}`;

export interface CreateRecapInput { name?: string; language?: string; rights_acknowledged: boolean; ai_connection_id?: string | null }
export function createRecap(api: ApiLike, projectId: string, body: CreateRecapInput): Promise<RecapProject> {
  return api.post<RecapProject>(`/projects/${enc(projectId)}/recap`, body, { projectId });
}
export function listRecaps(api: ApiLike, projectId: string): Promise<RecapProject[]> {
  return api.get<RecapProject[]>(`/projects/${enc(projectId)}/recap`, { projectId });
}
export function deleteRecap(api: ApiLike, projectId: string, recapId: string): Promise<void> {
  return api.delete<void>(recapPath(projectId, recapId), { projectId });
}
export function getRecap(api: ApiLike, projectId: string, recapId: string): Promise<RecapProject> {
  return api.get<RecapProject>(recapPath(projectId, recapId), { projectId });
}
export function listRecapItems(api: ApiLike, projectId: string, recapId: string): Promise<RecapItem[]> {
  return api.get<RecapItem[]>(`${recapPath(projectId, recapId)}/items`, { projectId });
}
export interface ImportRecapInput { path?: string; url?: string; urls?: string; rights_acknowledged: boolean }
export interface RecapImportFailure { status: "failed"; error_code?: string; error_message?: string }
export function importRecapItems(api: ApiLike, projectId: string, recapId: string, body: ImportRecapInput): Promise<Array<RecapItem | RecapImportFailure>> {
  return api.post<Array<RecapItem | RecapImportFailure>>(`${recapPath(projectId, recapId)}/items/import`, body, { projectId });
}
export function deleteRecapItem(api: ApiLike, projectId: string, recapId: string, itemId: string): Promise<void> {
  return api.delete<void>(itemPath(projectId, recapId, itemId), { projectId });
}
export function understandRecapItem(api: ApiLike, projectId: string, recapId: string, itemId: string): Promise<RecapJob> {
  return api.post<RecapJob>(`${itemPath(projectId, recapId, itemId)}/understand`, undefined, { projectId });
}
export function getRecapTranscript(api: ApiLike, projectId: string, recapId: string, itemId: string) {
  return api.get<Record<string, unknown>>(`${itemPath(projectId, recapId, itemId)}/transcript`, { projectId });
}
export function getRecapScenes(api: ApiLike, projectId: string, recapId: string, itemId: string) {
  return api.get<Record<string, unknown>>(`${itemPath(projectId, recapId, itemId)}/scenes`, { projectId });
}
export function createRecapScript(api: ApiLike, projectId: string, recapId: string, itemId: string, body: Record<string, unknown> = {}): Promise<RecapScript> {
  return api.post<RecapScript>(`${itemPath(projectId, recapId, itemId)}/scripts`, body, { projectId });
}
export function regenerateRecapScript(api: ApiLike, projectId: string, recapId: string, scriptId: string, body: Record<string, unknown> = {}): Promise<RecapScript> {
  return api.post<RecapScript>(`${recapPath(projectId, recapId)}/scripts/${enc(scriptId)}/regenerate`, body, { projectId });
}
export function updateRecapScript(api: ApiLike, projectId: string, recapId: string, scriptId: string, body: { scene_segments?: unknown; text?: string; approve?: boolean }): Promise<RecapScript> {
  return api.put<RecapScript>(`${recapPath(projectId, recapId)}/scripts/${enc(scriptId)}`, body, { projectId });
}
export function listRecapVoices(api: ApiLike, projectId: string): Promise<RecapVoice[]> {
  return api.get<RecapVoice[]>(`/projects/${enc(projectId)}/recap/voices`, { projectId });
}
export interface NarrationInput { script_id: string; voice_id: string; speed?: number; pitch?: number; volume?: number; allow_cloud?: boolean }
export function previewRecapNarration(api: ApiLike, projectId: string, recapId: string, itemId: string, body: NarrationInput): Promise<RecapJob> {
  return api.post<RecapJob>(`${itemPath(projectId, recapId, itemId)}/narration/preview`, body, { projectId });
}
export function synthesizeRecapNarration(api: ApiLike, projectId: string, recapId: string, itemId: string, body: NarrationInput): Promise<RecapJob> {
  return api.post<RecapJob>(`${itemPath(projectId, recapId, itemId)}/narration`, body, { projectId });
}
export function getRecapMix(api: ApiLike, projectId: string, recapId: string, itemId: string): Promise<MixSettings> {
  return api.get<MixSettings>(`${itemPath(projectId, recapId, itemId)}/mix`, { projectId });
}
export function getRecapNarration(api: ApiLike, projectId: string, recapId: string, itemId: string): Promise<RecapNarration> {
  return api.get<RecapNarration>(`${itemPath(projectId, recapId, itemId)}/narration`, { projectId });
}
export function saveRecapMix(api: ApiLike, projectId: string, recapId: string, itemId: string, body: MixSettings) {
  return api.put<MixSettings & { item_id: string }>(`${itemPath(projectId, recapId, itemId)}/mix`, body, { projectId });
}
export function renderRecapItem(api: ApiLike, projectId: string, recapId: string, itemId: string, narrationId: string): Promise<RecapJob> {
  return api.post<RecapJob>(`${itemPath(projectId, recapId, itemId)}/render`, { narration_id: narrationId }, { projectId });
}
export function getRecapTimeline(api: ApiLike, projectId: string, recapId: string): Promise<RecapTimeline | null> {
  return api.get<RecapTimeline | null>(`${recapPath(projectId, recapId)}/timeline`, { projectId });
}
export function saveRecapTimeline(api: ApiLike, projectId: string, recapId: string, itemOrder: string[], expectedVersion?: number | null): Promise<RecapTimeline> {
  return api.put<RecapTimeline>(`${recapPath(projectId, recapId)}/timeline`, { item_order: itemOrder, expected_version: expectedVersion ?? null }, { projectId });
}
export function assembleRecap(api: ApiLike, projectId: string, recapId: string, timelineVersion: number): Promise<RecapJob> {
  return api.post<RecapJob>(`${recapPath(projectId, recapId)}/assemble`, { timeline_version: timelineVersion }, { projectId });
}
export function listRecapJobs(api: ApiLike, projectId: string, recapId: string): Promise<RecapJob[]> {
  return api.get<RecapJob[]>(`${recapPath(projectId, recapId)}/jobs`, { projectId });
}
export function getRecapJob(api: ApiLike, projectId: string, recapId: string, jobId: string): Promise<RecapJob> {
  return api.get<RecapJob>(`${recapPath(projectId, recapId)}/jobs/${enc(jobId)}`, { projectId });
}
export function cancelRecapJob(api: ApiLike, projectId: string, recapId: string, jobId: string): Promise<RecapJob> {
  return api.post<RecapJob>(`${recapPath(projectId, recapId)}/jobs/${enc(jobId)}/cancel`, undefined, { projectId });
}
export function pauseRecapJob(api: ApiLike, projectId: string, recapId: string, jobId: string): Promise<RecapJob> {
  return api.post<RecapJob>(`${recapPath(projectId, recapId)}/jobs/${enc(jobId)}/pause`, undefined, { projectId });
}
export function retryRecapJob(api: ApiLike, projectId: string, recapId: string, jobId: string): Promise<RecapJob> {
  return api.post<RecapJob>(`${recapPath(projectId, recapId)}/jobs/${enc(jobId)}/retry`, undefined, { projectId });
}
export function getRecapScript(api: ApiLike, projectId: string, recapId: string, itemId: string): Promise<RecapScript> {
  return api.get<RecapScript>(`${itemPath(projectId, recapId, itemId)}/script`, { projectId });
}
export function recapArtifactUrl(projectId: string, recapId: string, artifactId: string): string {
  return `${recapPath(projectId, recapId)}/artifacts/${enc(artifactId)}/download`;
}
