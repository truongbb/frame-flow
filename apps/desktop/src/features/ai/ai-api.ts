import type { ApiLike } from "@/lib/api/api-like";

export type AIProtocol = "gemini_native" | "openai_chat_completions";
export type AICapability = "text" | "tools" | "image" | "audio" | "video" | "continuation" | "usage";
export type AIProbeStatus = "untested" | "ok" | "auth_failed" | "rate_limited" | "unreachable" | "failed";

export interface AIConnectionInput {
  label: string;
  provider: string;
  protocol: AIProtocol;
  base_url: string;
  model: string;
  timeout_s: number;
}

export interface AIConnection extends AIConnectionInput {
  id: string;
  revision: number;
  key_present: boolean;
  capabilities: Partial<Record<AICapability, boolean | null>>;
  probe_status: AIProbeStatus;
  updated_at: string;
}

export interface AIModel {
  id: string;
  label: string;
}

export const AI_CONNECTIONS = "/settings/ai-connections";
const connectionPath = (id: string) => `${AI_CONNECTIONS}/${encodeURIComponent(id)}`;

export function listAIConnections(api: ApiLike) {
  return api.get<{ connections: AIConnection[] }>(AI_CONNECTIONS);
}

export function saveAIConnection(api: ApiLike, input: AIConnectionInput, saved: AIConnection | null) {
  return saved
    ? api.put<AIConnection>(connectionPath(saved.id), { ...input, expected_revision: saved.revision })
    : api.post<AIConnection>(AI_CONNECTIONS, input);
}

export function updateAICredential(api: ApiLike, connection: AIConnection, key: string | null) {
  const path = `${connectionPath(connection.id)}/credential`;
  return key === null
    ? api.delete<AIConnection>(`${path}?expected_revision=${connection.revision}`)
    : api.put<AIConnection>(path, { api_key: key, expected_revision: connection.revision });
}

export function probeAIConnection(api: ApiLike, id: string) {
  return api.post<AIConnection>(`${connectionPath(id)}/probe`);
}

export function listAIModels(api: ApiLike, id: string) {
  return api.get<{ models: AIModel[] }>(`${connectionPath(id)}/models`);
}

export function deleteAIConnection(api: ApiLike, connection: AIConnection) {
  return api.delete<void>(`${connectionPath(connection.id)}?expected_revision=${connection.revision}`);
}

export type AIRunState =
  | "queued" | "running" | "waiting_job" | "waiting_auth" | "waiting_quota"
  | "waiting_review" | "completed" | "failed" | "cancelled";

export interface AIRun {
  id: string;
  source_id: string;
  connection_id: string;
  state: AIRunState;
  step: string;
  turn_count: number;
  repair_count: number;
  max_turns: number;
  max_repairs: number;
  error_detail: string | null;
  created_at: string;
  updated_at: string;
  issues: Array<Record<string, unknown>>;
  changes: Array<Record<string, unknown>>;
  usage: Record<string, number>;
}

interface AIRunInput {
  connection_id: string;
  expected_editor_revision: number;
  max_turns: number;
  max_repairs: number;
  goal?: string;
}

const sourceRunsPath = (sourceId: string) => `/sources/${encodeURIComponent(sourceId)}/ai-runs`;
const runPath = (id: string) => `/ai-runs/${encodeURIComponent(id)}`;

export function listAIRuns(api: ApiLike, projectId: string, sourceId: string) {
  return api.get<{ runs: AIRun[] }>(sourceRunsPath(sourceId), { projectId });
}

export function startAIRun(api: ApiLike, projectId: string, sourceId: string, input: AIRunInput) {
  return api.post<AIRun>(sourceRunsPath(sourceId), input, { projectId });
}

export function getAIRun(api: ApiLike, projectId: string, id: string, signal?: AbortSignal) {
  return api.get<AIRun>(runPath(id), { projectId, signal });
}

export function changeAIRun(api: ApiLike, projectId: string, id: string, action: "resume" | "cancel") {
  return api.post<AIRun>(`${runPath(id)}/${action}`, undefined, { projectId });
}

export interface AIContentChange {
  command_id: string;
  actor: "ai" | "user";
  kind: "segments" | "speech";
  base_editor_revision: number;
  base_extraction_id: string | null;
  reason: string;
  evidence_ids: string[];
  before: AIContentRow[];
  after: AIContentRow[];
  result: Record<string, unknown>;
  created_at: string;
  reverts_command_id: string | null;
}

export interface AIContentRow {
  id: string;
  start_ms: number;
  end_ms: number;
  source_text?: string;
  translated_text?: string | null;
  spoken_text?: string;
  voice_enabled: boolean;
  review_status?: string;
  translation_status?: string;
}

export function listAIContentChanges(api: ApiLike, projectId: string, runId: string) {
  return api.get<{ changes: AIContentChange[] }>(`${runPath(runId)}/changes`, { projectId });
}

export function revertAIContentChange(api: ApiLike, projectId: string, runId: string, commandId: string, editorRevision: number) {
  return api.post<{
    command_id: string;
    kind: AIContentChange["kind"];
    applied_revision: number;
    speech_revision?: number | null;
  }>(`${runPath(runId)}/revert`, { command_id: commandId, expected_editor_revision: editorRevision }, { projectId });
}
