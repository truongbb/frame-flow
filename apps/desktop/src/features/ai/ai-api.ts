import type { ApiLike } from "@/lib/api/api-like";

export type AIProtocol = "gemini_native" | "openai_chat_completions" | "anthropic_messages";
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
  /** Off: never picked for a new AI run (runs already using it go on). Missing from older engines: on. */
  enabled?: boolean;
  key_present: boolean;
  /** A masked form of the stored key (e.g. "sk-K••••3xXA"); null when there is none to show. */
  key_hint?: string | null;
  capabilities: Partial<Record<AICapability, boolean | null>>;
  probe_status: AIProbeStatus;
  probe_detail?: string | null;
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

/** Turn a connection on or off. Not a configuration change: the revision stays, so no expected_revision. */
export function setAIConnectionEnabled(api: ApiLike, id: string, enabled: boolean) {
  return api.put<AIConnection>(`${connectionPath(id)}/enabled`, { enabled });
}

/** Older engines do not send `enabled`: a connection is on unless it says otherwise. */
export const isConnectionEnabled = (connection: Pick<AIConnection, "enabled">) => connection.enabled !== false;

export function probeAIConnection(api: ApiLike, id: string) {
  return api.post<AIConnection>(`${connectionPath(id)}/probe`);
}

export function listAIModels(api: ApiLike, id: string) {
  return api.get<{ models: AIModel[] }>(`${connectionPath(id)}/models`);
}

/** Models of an endpoint that is not saved yet. Only a key typed for this endpoint is sent; a stored key never is. */
export function listDraftAIModels(api: ApiLike, draft: Pick<AIConnectionInput, "protocol" | "base_url" | "timeout_s">, key: string) {
  const { protocol, base_url, timeout_s } = draft;
  return api.post<{ models: AIModel[] }>(`${AI_CONNECTIONS}/models`, { protocol, base_url, timeout_s, ...(key ? { api_key: key } : {}) });
}

export function deleteAIConnection(api: ApiLike, connection: AIConnection) {
  return api.delete<void>(`${connectionPath(connection.id)}?expected_revision=${connection.revision}`);
}

export type AIRunState =
  | "queued" | "running" | "waiting_job" | "waiting_auth" | "waiting_quota"
  | "waiting_review" | "completed" | "failed" | "cancelled";

export interface AIRun {
  request_timeout_s?: number | null;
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
  /** Set while a queued run waits for an automatic retry of a transient provider failure. */
  retry_next_at?: string | null;
  retry_attempt?: number | null;
  retry_limit?: number | null;
  retry_code?: string | null;
  /** Set on a paused or failed run: the automatic retries it made before stopping. */
  auto_retries_used?: number | null;
}

const sourceRunsPath = (sourceId: string) => `/sources/${encodeURIComponent(sourceId)}/ai-runs`;
const runPath = (id: string) => `/ai-runs/${encodeURIComponent(id)}`;

export function listAIRuns(api: ApiLike, projectId: string, sourceId: string) {
  return api.get<{ runs: AIRun[] }>(sourceRunsPath(sourceId), { projectId });
}

export function getAIRun(api: ApiLike, projectId: string, id: string, signal?: AbortSignal) {
  return api.get<AIRun>(runPath(id), { projectId, signal });
}

export function changeAIRun(api: ApiLike, projectId: string, id: string, action: "resume" | "cancel", input?: { max_turns?: number; max_repairs?: number; request_timeout_s?: number; retry_model_request?: boolean; expected_editor_revision?: number; note?: string }) {
  return api.post<AIRun>(`${runPath(id)}/${action}`, input, { projectId });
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

export interface AIReviewOutcome { scope: string; outcome: "pass" | "fail" | "incomplete"; summary: string }

export interface AIRunSummary { reviews: AIReviewOutcome[]; cues_changed: number; cues_translated: number; voice_chosen: string | null }

export function getAIRunSummary(api: ApiLike, projectId: string, runId: string) {
  return api.get<AIRunSummary>(`${runPath(runId)}/summary`, { projectId });
}

/** Starts a new run; the engine adds open issues and a short recap to the note. */
export function continueAIRun(api: ApiLike, projectId: string, sourceId: string, note: string | null) {
  return api.post<AIRun>(`${sourceRunsPath(sourceId)}/continue`, { note }, { projectId });
}

/** Final render of the approved preview (the existing render route, purpose `final`). */
export function renderFinal(api: ApiLike, projectId: string, sourceId: string, editorRevision: number) {
  return api.post<{ snapshot_id: string; job_id: string; job_revision: number }>(
    `/sources/${encodeURIComponent(sourceId)}/render`,
    { expected_editor_revision: editorRevision, voice_artifact_ids: null },
    { projectId },
  );
}
