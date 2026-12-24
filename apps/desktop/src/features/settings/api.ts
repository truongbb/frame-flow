import type { ApiLike } from "@/lib/api/api-like";
import type { components } from "@/lib/api/schema";
import type {
  HealthResponse, JobAccepted, ModelInstallResponse, ModelState, ModelsResponse, ProviderCredentialPut, ProviderCredentialState,
  ProviderSettingsPut, ProviderSettingsResponse, SourceCredentialView, ToolsState, YtDlpVersions, WorkflowSettings,
} from "@/lib/api/types";

const enc = encodeURIComponent;
export type CookiePlatform = SourceCredentialView["platform"];

// App-wide settings routes: no project header.
export function listModels(api: ApiLike): Promise<ModelState[]> {
  return api.get<ModelsResponse>("/models").then((r) => r.models);
}
export function installModel(api: ApiLike, modelId: string): Promise<ModelInstallResponse> {
  return api.post<ModelInstallResponse>(`/models/${enc(modelId)}/install`);
}
/** Deletes the model's files. The engine refuses with 409 while a job uses the model. */
export function uninstallModel(api: ApiLike, modelId: string): Promise<ModelState> {
  return api.delete<ModelState>(`/models/${enc(modelId)}`);
}

// M4 provider settings. Stored keys are write-only: responses carry key_present, never the key.
export function getProviderSettings(api: ApiLike): Promise<ProviderSettingsResponse> {
  return api.get<ProviderSettingsResponse>("/settings/providers");
}
/** Full replacement: providers missing from `body` are removed together with their stored keys. */
export function putProviderSettings(api: ApiLike, body: ProviderSettingsPut): Promise<ProviderSettingsResponse> {
  return api.put<ProviderSettingsResponse>("/settings/providers", body);
}
export function putProviderKey(api: ApiLike, providerId: string, value: string): Promise<ProviderCredentialState> {
  const body: ProviderCredentialPut = { value };
  return api.put<ProviderCredentialState>(`/settings/providers/${enc(providerId)}/credential`, body);
}
export function deleteProviderKey(api: ApiLike, providerId: string): Promise<ProviderCredentialState> {
  return api.delete<ProviderCredentialState>(`/settings/providers/${enc(providerId)}/credential`);
}

// M2 source cookies and yt-dlp.
export function listSourceCredentials(api: ApiLike): Promise<SourceCredentialView[]> {
  return api.get<SourceCredentialView[]>("/settings/source-credentials");
}
/** Multipart PUT with the form field "file"; the response never contains cookie contents. */
export function importSourceCookies(api: ApiLike, platform: CookiePlatform, file: File): Promise<SourceCredentialView> {
  const form = new FormData();
  form.append("file", file);
  return api.putForm<SourceCredentialView>(`/settings/source-credentials/${enc(platform)}`, form);
}
export function deleteSourceCookies(api: ApiLike, platform: CookiePlatform): Promise<void> {
  return api.delete<void>(`/settings/source-credentials/${enc(platform)}`);
}
export function getTools(api: ApiLike): Promise<ToolsState> {
  return api.get<ToolsState>("/tools");
}
/** Installs the newest release, or switches to `version`. */
export function updateYtDlp(api: ApiLike, version?: string): Promise<JobAccepted> {
  return version === undefined ? api.post<JobAccepted>("/tools/yt-dlp/update") : api.post<JobAccepted>("/tools/yt-dlp/update", { version });
}
export function getYtDlpVersions(api: ApiLike): Promise<YtDlpVersions> {
  return api.get<YtDlpVersions>("/tools/yt-dlp/versions");
}
export function rollbackYtDlp(api: ApiLike): Promise<ToolsState> {
  return api.post<ToolsState>("/tools/yt-dlp/rollback");
}
export function getHealth(api: ApiLike): Promise<HealthResponse> {
  return api.get<HealthResponse>("/health");
}

// Workflow modes: app-wide default mode, AI connection and run limits.
export function getWorkflowSettings(api: ApiLike): Promise<WorkflowSettings> {
  return api.get<WorkflowSettings>("/settings/workflow");
}
export function putWorkflowSettings(api: ApiLike, body: WorkflowSettings): Promise<WorkflowSettings> {
  return api.put<WorkflowSettings>("/settings/workflow", body);
}

// Voice-clone engines: global readiness of ViZipVoice, F5 and VieNeu-TTS.
export const VOICE_ENGINES = "/voice-engines";
export type VoiceEnginesView = components["schemas"]["VoiceEnginesView"];
export type VoiceEngineStatus = components["schemas"]["VoiceEngineStatus"];
export function getVoiceEngines(api: ApiLike): Promise<VoiceEnginesView> {
  return api.get<VoiceEnginesView>(VOICE_ENGINES);
}
